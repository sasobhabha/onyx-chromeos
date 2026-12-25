#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <unistd.h>

struct gbm_bo;
struct gbm_device;

extern int gbm_bo_get_fd_for_plane(struct gbm_bo *bo, int plane);
extern uint32_t gbm_bo_get_stride_for_plane(struct gbm_bo *bo, int plane);
extern uint32_t gbm_bo_get_height(struct gbm_bo *bo);
extern uint32_t gbm_bo_get_format(struct gbm_bo *bo);
extern void *gbm_bo_map(struct gbm_bo *bo, uint32_t x, uint32_t y,
                        uint32_t width, uint32_t height, uint32_t flags,
                        uint32_t *stride, void **map_data);

static int fix_dri_flags(const char *path, int flags) {
    if (path && strncmp(path, "/dev/dri/", 9) == 0 &&
        (flags & O_ACCMODE) == O_RDONLY) {
        return (flags & ~O_ACCMODE) | O_RDWR;
    }
    return flags;
}

int open(const char *path, int flags, ...) {
    static int (*real_open)(const char *, int, ...);
    if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_list ap; va_start(ap, flags); mode_t mode = va_arg(ap, mode_t); va_end(ap);
        return real_open(path, fix_dri_flags(path, flags), mode);
    }
    return real_open(path, fix_dri_flags(path, flags));
}

int open64(const char *path, int flags, ...) {
    static int (*real_open64)(const char *, int, ...);
    if (!real_open64) real_open64 = dlsym(RTLD_NEXT, "open64");
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_list ap; va_start(ap, flags); mode_t mode = va_arg(ap, mode_t); va_end(ap);
        return real_open64(path, fix_dri_flags(path, flags), mode);
    }
    return real_open64(path, fix_dri_flags(path, flags));
}

int openat(int dirfd, const char *path, int flags, ...) {
    static int (*real_openat)(int, const char *, int, ...);
    if (!real_openat) real_openat = dlsym(RTLD_NEXT, "openat");
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_list ap; va_start(ap, flags); mode_t mode = va_arg(ap, mode_t); va_end(ap);
        return real_openat(dirfd, path, fix_dri_flags(path, flags), mode);
    }
    return real_openat(dirfd, path, fix_dri_flags(path, flags));
}

int openat64(int dirfd, const char *path, int flags, ...) {
    static int (*real_openat64)(int, const char *, int, ...);
    if (!real_openat64) real_openat64 = dlsym(RTLD_NEXT, "openat64");
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_list ap; va_start(ap, flags); mode_t mode = va_arg(ap, mode_t); va_end(ap);
        return real_openat64(dirfd, path, fix_dri_flags(path, flags), mode);
    }
    return real_openat64(dirfd, path, fix_dri_flags(path, flags));
}

struct gbm_bo *gbm_bo_create(struct gbm_device *gbm, uint32_t width, uint32_t height,
                             uint32_t format, uint32_t flags) {
    static struct gbm_bo *(*real_create)(struct gbm_device *, uint32_t, uint32_t, uint32_t, uint32_t);
    if (!real_create) real_create = dlsym(RTLD_NEXT, "gbm_bo_create");
    uint32_t mesa_flags = flags & 0x1Fu;
    if (!mesa_flags) mesa_flags = 0x5u; /* SCANOUT | RENDERING */
    struct gbm_bo *bo = real_create(gbm, width, height, format, mesa_flags);
    if (!bo) bo = real_create(gbm, width, height, format, 0x5u);
    if (!bo) bo = real_create(gbm, width, height, format, 0x15u);
    return bo;
}

struct gbm_bo *gbm_bo_create_with_modifiers(struct gbm_device *gbm,
                                            uint32_t width, uint32_t height,
                                            uint32_t format,
                                            const uint64_t *modifiers,
                                            unsigned int count) {
    static struct gbm_bo *(*real_cwm2)(struct gbm_device *, uint32_t, uint32_t, uint32_t,
                                       const uint64_t *, unsigned int, uint32_t);
    if (!real_cwm2) real_cwm2 = dlsym(RTLD_NEXT, "gbm_bo_create_with_modifiers2");
    /*
     * On kmsro (mediatek-drm + panfrost), gbm_bo_create_with_modifiers() passes
     * flags=0 which omits GBM_BO_USE_SCANOUT! Always request SCANOUT|RENDERING
     * with linear modifier 0 so mediatek-drm OVL scanout succeeds cleanly.
     */
    struct gbm_bo *bo = NULL;
    if (real_cwm2 && modifiers && count > 0) {
        bo = real_cwm2(gbm, width, height, format, modifiers, count, 0x5u /* SCANOUT|RENDERING */);
    }
    if (!bo && real_cwm2) {
        uint64_t linear = 0;
        bo = real_cwm2(gbm, width, height, format, &linear, 1, 0x5u);
    }
    if (!bo) {
        bo = gbm_bo_create(gbm, width, height, format, 0x15u);
    }
    return bo;
}

struct gbm_import_fd_data_shim {
    int fd;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t format;
};

struct gbm_import_fd_modifier_data_shim {
    uint32_t width;
    uint32_t height;
    uint32_t format;
    uint32_t num_fds;
    int fds[4];
    int strides[4];
    int offsets[4];
    uint64_t modifier;
};

struct gbm_bo *gbm_bo_import(struct gbm_device *gbm, uint32_t type,
                             void *buffer, uint32_t usage) {
    static struct gbm_bo *(*real_import)(struct gbm_device *, uint32_t, void *, uint32_t);
    if (!real_import) real_import = dlsym(RTLD_NEXT, "gbm_bo_import");
    uint32_t mesa_usage = usage & 0x1Fu;
    struct gbm_bo *bo = real_import(gbm, type, buffer, mesa_usage);
    if (!bo && mesa_usage != 0) {
        bo = real_import(gbm, type, buffer, 0);
    }
    if (!bo) {
        bo = real_import(gbm, type, buffer, 0x4u /* RENDERING */);
    }
    /* Fallback: convert linear 1-plane GBM_BO_IMPORT_FD_MODIFIER (0x5505) -> GBM_BO_IMPORT_FD (0x5503) */
    if (!bo && type == 0x5505U && buffer) {
        const struct gbm_import_fd_modifier_data_shim *m = buffer;
        if (m->num_fds >= 1) {
            struct gbm_import_fd_data_shim d = {
                .fd = m->fds[0],
                .width = m->width,
                .height = m->height,
                .stride = (uint32_t)m->strides[0],
                .format = m->format,
            };
            bo = real_import(gbm, 0x5503U, &d, mesa_usage);
            if (!bo) bo = real_import(gbm, 0x5503U, &d, 0);
            if (!bo) bo = real_import(gbm, 0x5503U, &d, 0x5u);
        }
    }
    if (!bo) {
        fprintf(stderr, "GBM_SHIM gbm_bo_import FAILED type=0x%x usage=0x%x\n", type, usage);
        fflush(stderr);
    }
    return bo;
}

int gbm_device_is_format_supported(struct gbm_device *gbm, uint32_t format, uint32_t flags) {
    static int (*real_supp)(struct gbm_device *, uint32_t, uint32_t);
    if (!real_supp) real_supp = dlsym(RTLD_NEXT, "gbm_device_is_format_supported");
    uint32_t mesa_flags = flags & 0x1Fu;
    if (!mesa_flags) mesa_flags = 0x5u;
    int r = real_supp(gbm, format, mesa_flags);
    if (!r && (format == 0x34325258U || format == 0x34325241U)) {
        r = real_supp(gbm, format, 0x5u);
    }
    return r;
}

int gbm_bo_get_plane_fd(struct gbm_bo *bo, size_t plane) {
    return gbm_bo_get_fd_for_plane(bo, (int)plane);
}

size_t gbm_bo_get_plane_size(struct gbm_bo *bo, size_t plane) {
    uint32_t stride = gbm_bo_get_stride_for_plane(bo, (int)plane);
    uint32_t height = gbm_bo_get_height(bo);
    uint32_t fmt = gbm_bo_get_format(bo);
    if (plane > 0 && (fmt == 0x3231564eU || fmt == 0x3132564eU ||
                      fmt == 0x32315659U || fmt == 0x32315559U)) {
        height = (height + 1) / 2;
    }
    return (size_t)stride * (size_t)height;
}

void *gbm_bo_map2(struct gbm_bo *bo, uint32_t x, uint32_t y,
                  uint32_t width, uint32_t height, uint32_t flags,
                  uint32_t *stride, void **map_data, int plane) {
    (void)plane;
    return gbm_bo_map(bo, x, y, width, height, flags, stride, map_data);
}

uint32_t gbm_bo_get_map_info(struct gbm_bo *bo) {
    (void)bo;
    return 0;
}

int gbm_detect_device_info(unsigned int screen, int fd, void *info) {
    (void)screen; (void)fd;
    if (info) memset(info, 0, 16);
    return 0;
}

int gbm_detect_device_info_path(unsigned int screen, const char *path, void *info) {
    (void)screen; (void)path;
    if (info) memset(info, 0, 16);
    return 0;
}
