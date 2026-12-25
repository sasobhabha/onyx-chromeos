// SPDX-License-Identifier: GPL-2.0
/*
 * mCube MC3416 3-axis accelerometer driver adapted for ChromeOS iioservice
 * on Amazon Fire HD 8 (2020 / MT8168 / onyx).
 *
 * Adds:
 *  - IIO triggered buffer (in_accel_{x,y,z} + soft timestamp)
 *  - Built-in hrtimer-backed "iioservice-<id>" trigger with sampling_frequency
 *  - ChromeOS iioservice attributes: location ("lid"), scale,
 *    in_accel_mount_matrix, sampling_frequency, sampling_frequency_available
 *  - Live-tunable axis transform module params (swap_xy, invert_x/y/z)
 */

#include <linux/bitfield.h>
#include <linux/bits.h>
#include <linux/cleanup.h>
#include <linux/delay.h>
#include <linux/hrtimer.h>
#include <linux/i2c.h>
#include <linux/input.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pm.h>
#include <linux/regmap.h>
#include <linux/regulator/consumer.h>
#include <linux/unaligned.h>
#include <linux/workqueue.h>

#include <linux/iio/buffer.h>
#include <linux/iio/iio.h>
#include <linux/iio/sysfs.h>
#include <linux/iio/trigger.h>
#include <linux/iio/trigger_consumer.h>
#include <linux/iio/triggered_buffer.h>

#define MC3416_REG_INTR_CTRL		0x06
#define MC3416_REG_MODE			0x07
#define MC3416_MODE_WAKE		0x41
#define MC3416_MODE_STANDBY		0x43
#define MC3416_REG_SR			0x08
#define MC3416_SR_RATE_MASK		GENMASK(2, 0)
#define MC3416_SR_RATE_2048HZ		5
#define MC3416_REG_XOUT_L		0x0d
#define MC3416_REG_CHIP_ID		0x18
#define MC3416_CHIP_ID			0xa0
#define MC3416_REG_RANGE		0x20
#define MC3416_RANGE_MASK		GENMASK(7, 4)
#define MC3416_RANGE_8G			2
#define MC3416_LPF_MASK			GENMASK(3, 0)
#define MC3416_LPF_RATE_DIV16		9

/* 9.80665 / 4096 */
#define MC3416_SCALE_8G_NANO		2394202
#define MC3416_DEFAULT_FREQ_HZ		10
#define MC3416_MAX_FREQ_HZ		100

static bool swap_xy = true;
module_param(swap_xy, bool, 0644);
MODULE_PARM_DESC(swap_xy, "Swap raw X and Y axes (default: true for onyx)");

static bool invert_x = false;
module_param(invert_x, bool, 0644);
MODULE_PARM_DESC(invert_x, "Invert X axis after swap (default: false for ChromeOS onyx)");

static bool invert_y = false;
module_param(invert_y, bool, 0644);
MODULE_PARM_DESC(invert_y, "Invert Y axis after swap (default: false for ChromeOS onyx)");

static bool invert_z = true;
module_param(invert_z, bool, 0644);
MODULE_PARM_DESC(invert_z, "Invert Z axis (default: true for onyx)");

static int force_dir = 0;
module_param(force_dir, int, 0644);
MODULE_PARM_DESC(force_dir, "Test override: 0=real, 1=(0,-1g,0), 2=(+1g,0,0), 3=(0,+1g,0), 4=(-1g,0,0)");

/* ChromeOS libmems GetMinMaxFrequency() expects "0.0 <min> <max>" (3 tokens) */
static const int mc3416_samp_freq_avail[] = {
	0, 0,
	1, 0,
	100, 0,
};

struct mc3416_data {
	struct regmap *regmap;
	struct iio_mount_matrix orientation;
	struct iio_trigger *trig;
	struct input_dev *tablet_sw;
	struct hrtimer timer;
	struct work_struct poll_work;
	struct mutex lock; /* protects I2C reads and timer state */
	int freq_hz;
	int freq_uhz;
	ktime_t period;
	bool trig_enabled;
	struct {
		s16 chans[3];
		aligned_s64 ts;
	} scan;
};

static const struct regmap_config mc3416_regmap_config = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = 0x4a,
};

static int mc3416_read_xyz(struct mc3416_data *data, s16 xyz[3])
{
	u8 buf[6];
	s16 rx, ry, rz, x, y, z;
	int ret;

	if (force_dir == 1) {
		xyz[0] = 0; xyz[1] = -4096; xyz[2] = 0;
		return 0;
	} else if (force_dir == 2) {
		xyz[0] = 4096; xyz[1] = 0; xyz[2] = 0;
		return 0;
	} else if (force_dir == 3) {
		xyz[0] = 0; xyz[1] = 4096; xyz[2] = 0;
		return 0;
	} else if (force_dir == 4) {
		xyz[0] = -4096; xyz[1] = 0; xyz[2] = 0;
		return 0;
	}

	scoped_guard(mutex, &data->lock)
		ret = regmap_bulk_read(data->regmap, MC3416_REG_XOUT_L,
				       buf, sizeof(buf));
	if (ret)
		return ret;

	rx = (s16)get_unaligned_le16(&buf[0]);
	ry = (s16)get_unaligned_le16(&buf[2]);
	rz = (s16)get_unaligned_le16(&buf[4]);

	if (swap_xy) {
		x = ry;
		y = rx;
	} else {
		x = rx;
		y = ry;
	}
	z = rz;

	if (invert_x)
		x = (x == S16_MIN) ? S16_MAX : -x;
	if (invert_y)
		y = (y == S16_MIN) ? S16_MAX : -y;
	if (invert_z)
		z = (z == S16_MIN) ? S16_MAX : -z;

	xyz[0] = x;
	xyz[1] = y;
	xyz[2] = z;
	return 0;
}

static const struct iio_mount_matrix *
mc3416_get_mount_matrix(const struct iio_dev *indio_dev,
			const struct iio_chan_spec *chan)
{
	struct mc3416_data *data = iio_priv(indio_dev);

	return &data->orientation;
}

static const struct iio_chan_spec_ext_info mc3416_ext_info[] = {
	IIO_MOUNT_MATRIX(IIO_SHARED_BY_TYPE, mc3416_get_mount_matrix),
	{ }
};

#define MC3416_CHANNEL(index, axis) {					\
	.type = IIO_ACCEL,						\
	.address = index,						\
	.modified = 1,							\
	.channel2 = IIO_MOD_##axis,					\
	.info_mask_separate = BIT(IIO_CHAN_INFO_RAW),			\
	.info_mask_shared_by_type = BIT(IIO_CHAN_INFO_SCALE),		\
	.info_mask_shared_by_all = BIT(IIO_CHAN_INFO_SAMP_FREQ),	\
	.info_mask_shared_by_all_available = BIT(IIO_CHAN_INFO_SAMP_FREQ), \
	.scan_index = index,						\
	.scan_type = {							\
		.sign = 's',						\
		.realbits = 16,						\
		.storagebits = 16,					\
		.endianness = IIO_CPU,					\
	},								\
	.ext_info = mc3416_ext_info,					\
}

static const struct iio_chan_spec mc3416_channels[] = {
	MC3416_CHANNEL(0, X),
	MC3416_CHANNEL(1, Y),
	MC3416_CHANNEL(2, Z),
	IIO_CHAN_SOFT_TIMESTAMP(3),
};

static void mc3416_update_period(struct mc3416_data *data, int hz, int uhz)
{
	u64 total_uhz;

	if (hz < 0)
		hz = 0;
	if (uhz < 0)
		uhz = 0;
	if (hz > MC3416_MAX_FREQ_HZ) {
		hz = MC3416_MAX_FREQ_HZ;
		uhz = 0;
	}

	data->freq_hz = hz;
	data->freq_uhz = uhz;

	total_uhz = (u64)hz * 1000000ULL + (u64)uhz;
	if (total_uhz == 0) {
		data->period = 0;
		hrtimer_cancel(&data->timer);
		return;
	}

	/* period_ns = 1e15 / total_uhz */
	data->period = ktime_set(0, div64_u64(1000000000000000ULL, total_uhz));
	if (data->trig_enabled)
		hrtimer_start(&data->timer, data->period, HRTIMER_MODE_REL);
}

static ssize_t location_show(struct device *dev,
			     struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "lid\n");
}
static IIO_DEVICE_ATTR_RO(location, 0);

static ssize_t scale_show(struct device *dev,
			  struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "0.%09d\n", MC3416_SCALE_8G_NANO);
}
static IIO_DEVICE_ATTR_RO(scale, 0);

static struct attribute *mc3416_attributes[] = {
	&iio_dev_attr_location.dev_attr.attr,
	&iio_dev_attr_scale.dev_attr.attr,
	NULL
};

static const struct attribute_group mc3416_attr_group = {
	.attrs = mc3416_attributes,
};

static int mc3416_read_raw(struct iio_dev *indio_dev,
			   struct iio_chan_spec const *chan,
			   int *val, int *val2, long mask)
{
	struct mc3416_data *data = iio_priv(indio_dev);
	s16 xyz[3];
	int ret;

	switch (mask) {
	case IIO_CHAN_INFO_RAW:
		ret = mc3416_read_xyz(data, xyz);
		if (ret)
			return ret;
		*val = xyz[chan->address];
		return IIO_VAL_INT;
	case IIO_CHAN_INFO_SCALE:
		*val = 0;
		*val2 = MC3416_SCALE_8G_NANO;
		return IIO_VAL_INT_PLUS_NANO;
	case IIO_CHAN_INFO_SAMP_FREQ:
		*val = data->freq_hz;
		*val2 = data->freq_uhz;
		return IIO_VAL_INT_PLUS_MICRO;
	default:
		return -EINVAL;
	}
}

static int mc3416_write_raw(struct iio_dev *indio_dev,
			    struct iio_chan_spec const *chan,
			    int val, int val2, long mask)
{
	struct mc3416_data *data = iio_priv(indio_dev);

	if (mask != IIO_CHAN_INFO_SAMP_FREQ)
		return -EINVAL;

	if (val < 0 || val2 < 0)
		return -EINVAL;

	mc3416_update_period(data, val, val2);
	return 0;
}

static int mc3416_read_avail(struct iio_dev *indio_dev,
			     struct iio_chan_spec const *chan,
			     const int **vals, int *type, int *length,
			     long mask)
{
	if (mask != IIO_CHAN_INFO_SAMP_FREQ)
		return -EINVAL;

	*vals = mc3416_samp_freq_avail;
	*type = IIO_VAL_INT_PLUS_MICRO;
	*length = ARRAY_SIZE(mc3416_samp_freq_avail);
	return IIO_AVAIL_LIST;
}

static const struct iio_info mc3416_info = {
	.attrs = &mc3416_attr_group,
	.read_raw = mc3416_read_raw,
	.write_raw = mc3416_write_raw,
	.read_avail = mc3416_read_avail,
};

static irqreturn_t mc3416_trigger_handler(int irq, void *p)
{
	struct iio_poll_func *pf = p;
	struct iio_dev *indio_dev = pf->indio_dev;
	struct mc3416_data *data = iio_priv(indio_dev);

	if (mc3416_read_xyz(data, data->scan.chans) == 0)
		iio_push_to_buffers_with_timestamp(indio_dev, &data->scan,
						   iio_get_time_ns(indio_dev));

	iio_trigger_notify_done(indio_dev->trig);
	return IRQ_HANDLED;
}

static void mc3416_poll_work(struct work_struct *work)
{
	struct mc3416_data *data = container_of(work, struct mc3416_data, poll_work);

	if (data->trig_enabled)
		iio_trigger_poll_nested(data->trig);
}

static enum hrtimer_restart mc3416_timer_fn(struct hrtimer *timer)
{
	struct mc3416_data *data = container_of(timer, struct mc3416_data, timer);

	if (!data->trig_enabled || data->period <= 0)
		return HRTIMER_NORESTART;

	schedule_work(&data->poll_work);
	hrtimer_forward_now(timer, data->period);
	return HRTIMER_RESTART;
}

static int mc3416_set_trigger_state(struct iio_trigger *trig, bool state)
{
	struct mc3416_data *data = iio_trigger_get_drvdata(trig);

	data->trig_enabled = state;
	if (state) {
		if (data->period <= 0)
			mc3416_update_period(data, MC3416_DEFAULT_FREQ_HZ, 0);
		else
			hrtimer_start(&data->timer, data->period, HRTIMER_MODE_REL);
	} else {
		hrtimer_cancel(&data->timer);
		cancel_work_sync(&data->poll_work);
	}
	return 0;
}

static const struct iio_trigger_ops mc3416_trigger_ops = {
	.set_trigger_state = mc3416_set_trigger_state,
};

static ssize_t sampling_frequency_show(struct device *dev,
				       struct device_attribute *attr, char *buf)
{
	struct iio_trigger *trig = to_iio_trigger(dev);
	struct mc3416_data *data = iio_trigger_get_drvdata(trig);
	int vals[2] = { data->freq_hz, data->freq_uhz };

	return iio_format_value(buf, IIO_VAL_INT_PLUS_MICRO, 2, vals);
}

static ssize_t sampling_frequency_store(struct device *dev,
					struct device_attribute *attr,
					const char *buf, size_t len)
{
	struct iio_trigger *trig = to_iio_trigger(dev);
	struct mc3416_data *data = iio_trigger_get_drvdata(trig);
	int hz = 0, fract = 0, ret;

	ret = iio_str_to_fixpoint(buf, 100000, &hz, &fract);
	if (ret)
		return ret;
	if (hz < 0 || fract < 0)
		return -EINVAL;

	mc3416_update_period(data, hz, fract);
	return len;
}

static DEVICE_ATTR_RW(sampling_frequency);

static struct attribute *mc3416_trig_attrs[] = {
	&dev_attr_sampling_frequency.attr,
	NULL
};

static const struct attribute_group mc3416_trig_attr_group = {
	.attrs = mc3416_trig_attrs,
};

static const struct attribute_group *mc3416_trig_attr_groups[] = {
	&mc3416_trig_attr_group,
	NULL
};

static int mc3416_standby(struct mc3416_data *data)
{
	return regmap_write(data->regmap, MC3416_REG_MODE, MC3416_MODE_STANDBY);
}

static int mc3416_start(struct mc3416_data *data)
{
	int ret;

	ret = mc3416_standby(data);
	if (ret)
		return ret;

	ret = regmap_update_bits(data->regmap, MC3416_REG_SR, MC3416_SR_RATE_MASK,
				 FIELD_PREP(MC3416_SR_RATE_MASK, MC3416_SR_RATE_2048HZ));
	if (ret)
		return ret;

	ret = regmap_write(data->regmap, MC3416_REG_RANGE,
			   FIELD_PREP(MC3416_RANGE_MASK, MC3416_RANGE_8G) |
			   FIELD_PREP(MC3416_LPF_MASK, MC3416_LPF_RATE_DIV16));
	if (ret)
		return ret;

	ret = regmap_write(data->regmap, MC3416_REG_INTR_CTRL, 0);
	if (ret)
		return ret;

	ret = regmap_write(data->regmap, MC3416_REG_MODE, MC3416_MODE_WAKE);
	if (ret)
		return ret;

	msleep(20);
	return 0;
}

static void mc3416_cleanup_action(void *arg)
{
	struct mc3416_data *data = arg;

	data->trig_enabled = false;
	hrtimer_cancel(&data->timer);
	cancel_work_sync(&data->poll_work);
	mc3416_standby(data);
}

static int mc3416_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct iio_dev *indio_dev;
	struct mc3416_data *data;
	unsigned int id;
	int ret;

	indio_dev = devm_iio_device_alloc(dev, sizeof(*data));
	if (!indio_dev)
		return -ENOMEM;

	data = iio_priv(indio_dev);
	i2c_set_clientdata(client, indio_dev);

	ret = devm_mutex_init(dev, &data->lock);
	if (ret)
		return ret;

	INIT_WORK(&data->poll_work, mc3416_poll_work);
	hrtimer_setup(&data->timer, mc3416_timer_fn, CLOCK_MONOTONIC, HRTIMER_MODE_REL);
	data->freq_hz = MC3416_DEFAULT_FREQ_HZ;
	data->freq_uhz = 0;
	data->period = ktime_set(0, NSEC_PER_SEC / MC3416_DEFAULT_FREQ_HZ);

	/* Identity mount matrix because axis orientation is applied in mc3416_read_xyz() */
	data->orientation = (struct iio_mount_matrix){
		.rotation = {
			"1", "0", "0",
			"0", "1", "0",
			"0", "0", "1",
		},
	};

	data->regmap = devm_regmap_init_i2c(client, &mc3416_regmap_config);
	if (IS_ERR(data->regmap))
		return dev_err_probe(dev, PTR_ERR(data->regmap),
				     "failed to initialize regmap\n");

	ret = devm_regulator_get_enable(dev, "vdd");
	if (ret)
		return dev_err_probe(dev, ret, "failed to enable vdd\n");

	msleep(5);

	ret = regmap_read(data->regmap, MC3416_REG_CHIP_ID, &id);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read the chip id\n");
	if (id != MC3416_CHIP_ID)
		return dev_err_probe(dev, -ENODEV, "unknown chip id 0x%02x\n", id);

	indio_dev->info = &mc3416_info;
	indio_dev->name = "mc3416";
	indio_dev->label = "accel-display";
	indio_dev->modes = INDIO_DIRECT_MODE;
	indio_dev->channels = mc3416_channels;
	indio_dev->num_channels = ARRAY_SIZE(mc3416_channels);

	ret = devm_add_action_or_reset(dev, mc3416_cleanup_action, data);
	if (ret)
		return ret;

	ret = mc3416_start(data);
	if (ret)
		return dev_err_probe(dev, ret, "failed to start\n");

	ret = devm_iio_triggered_buffer_setup(dev, indio_dev,
					      &iio_pollfunc_store_time,
					      mc3416_trigger_handler, NULL);
	if (ret)
		return dev_err_probe(dev, ret, "failed to setup triggered buffer\n");

	data->trig = devm_iio_trigger_alloc(dev, "iioservice-%d", iio_device_id(indio_dev));
	if (!data->trig)
		return -ENOMEM;

	data->trig->ops = &mc3416_trigger_ops;
	data->trig->dev.parent = dev;
	data->trig->dev.groups = mc3416_trig_attr_groups;
	iio_trigger_set_drvdata(data->trig, data);

	ret = devm_iio_trigger_register(dev, data->trig);
	if (ret)
		return dev_err_probe(dev, ret, "failed to register trigger\n");

	/* Expose SW_TABLET_MODE=1 so ChromeOS powerd/Ash sets is_in_tablet_physical_state_=true */
	data->tablet_sw = devm_input_allocate_device(dev);
	if (data->tablet_sw) {
		data->tablet_sw->name = "onyx-tablet-mode-switch";
		data->tablet_sw->phys = "onyx/tablet-mode";
		data->tablet_sw->id.bustype = BUS_VIRTUAL;
		input_set_capability(data->tablet_sw, EV_SW, SW_TABLET_MODE);
		if (input_register_device(data->tablet_sw) == 0) {
			input_report_switch(data->tablet_sw, SW_TABLET_MODE, 1);
			input_sync(data->tablet_sw);
		}
	}

	return devm_iio_device_register(dev, indio_dev);
}

static int mc3416_suspend(struct device *dev)
{
	struct iio_dev *indio_dev = dev_get_drvdata(dev);
	struct mc3416_data *data = iio_priv(indio_dev);

	hrtimer_cancel(&data->timer);
	cancel_work_sync(&data->poll_work);
	return mc3416_standby(data);
}

static int mc3416_resume(struct device *dev)
{
	struct iio_dev *indio_dev = dev_get_drvdata(dev);
	struct mc3416_data *data = iio_priv(indio_dev);
	int ret;

	ret = mc3416_start(data);
	if (ret)
		return ret;
	if (data->trig_enabled && data->period > 0)
		hrtimer_start(&data->timer, data->period, HRTIMER_MODE_REL);
	return 0;
}

static DEFINE_SIMPLE_DEV_PM_OPS(mc3416_pm_ops, mc3416_suspend, mc3416_resume);

static const struct i2c_device_id mc3416_id[] = {
	{ .name = "mc3416" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, mc3416_id);

static const struct of_device_id mc3416_of_match[] = {
	{ .compatible = "mcube,mc3416" },
	{ }
};
MODULE_DEVICE_TABLE(of, mc3416_of_match);

static struct i2c_driver mc3416_driver = {
	.driver = {
		.name = "mc3416",
		.of_match_table = mc3416_of_match,
		.pm = pm_sleep_ptr(&mc3416_pm_ops),
	},
	.probe = mc3416_probe,
	.id_table = mc3416_id,
};
module_i2c_driver(mc3416_driver);

MODULE_DESCRIPTION("mCube MC3416 3-axis accelerometer driver (ChromeOS iioservice)");
MODULE_LICENSE("GPL");
