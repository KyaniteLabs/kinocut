"""Optional compiled POSIX C fast path for the process guardian supervisor."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .data_dirs import crush_home

_GUARDIAN_C_SOURCE = r"""
#ifndef __APPLE__
#define _POSIX_C_SOURCE 200809L
#endif
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

struct watch_ctx { pid_t group; int pipe_fd; };

static ssize_t write_all(int fd, const void *buf, size_t n) {
    const char *p = (const char *)buf;
    size_t left = n;
    while (left > 0) {
        ssize_t w = write(fd, p, left);
        if (w < 0) { if (errno == EINTR) continue; return -1; }
        p += w; left -= (size_t)w;
    }
    return (ssize_t)n;
}

static void write_err(int fd, int err) {
    char buf[32]; int len = snprintf(buf, sizeof(buf), "E%d", err > 0 ? err : EIO);
    if (len > 0) (void)write_all(fd, buf, (size_t)len);
    close(fd);
}

static int parse_int(const char *s, int min_val, int *out) {
    if (!s || !*s) return -1;
    const char *p = (*s == '-' && min_val < 0) ? s + 1 : s;
    if (!*p) return -1;
    for (; *p; p++) if (*p < '0' || *p > '9') return -1;
    errno = 0; char *end = NULL; long val = strtol(s, &end, 10);
    if (errno != 0 || !end || *end != '\0' || val < min_val || val > INT_MAX) return -1;
    *out = (int)val; return 0;
}

static int parse_csv(const char *csv, int **out_fds, size_t *out_n) {
    *out_fds = NULL; *out_n = 0;
    if (!csv || !*csv) return 0;
    size_t cap = 8, n = 0;
    int *fds = (int *)malloc(cap * sizeof(int));
    if (!fds) return -1;
    for (const char *p = csv;;) {
        const char *c = strchr(p, ','); size_t len = c ? (size_t)(c - p) : strlen(p);
        char tok[16]; int val = -1;
        if (len == 0 || len >= 16) { free(fds); return -1; }
        memcpy(tok, p, len); tok[len] = '\0';
        if (parse_int(tok, 0, &val) != 0) { free(fds); return -1; }
        if (n == cap) {
            cap *= 2; int *tmp = (int *)realloc(fds, cap * sizeof(int));
            if (!tmp) { free(fds); return -1; }
            fds = tmp;
        }
        fds[n++] = val;
        if (!c) break;
        p = c + 1;
    }
    *out_fds = fds; *out_n = n; return 0;
}

static int in_list(int fd, const int *fds, size_t n) {
    for (size_t i = 0; i < n; i++) if (fds[i] == fd) return 1;
    return 0;
}

static void set_cloexec(int fd, int on) {
    int flags = fcntl(fd, F_GETFD);
    if (flags >= 0) (void)fcntl(fd, F_SETFD, on ? (flags | FD_CLOEXEC) : (flags & ~FD_CLOEXEC));
}

static void close_extra_fds(const int *keep, size_t keep_n, int exec_w) {
    for (int fd = 0; fd <= 2; fd++) set_cloexec(fd, 0);
    for (size_t i = 0; i < keep_n; i++) set_cloexec(keep[i], 0);
    DIR *d = opendir("/dev/fd");
    if (!d) d = opendir("/proc/self/fd");
    if (d) {
        int dfd = dirfd(d), fds[512], count = 0, overflow = 0; struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            int fd = -1;
            if (parse_int(ent->d_name, 0, &fd) != 0 || fd < 3 || fd == dfd || fd == exec_w || in_list(fd, keep, keep_n)) continue;
            if (count < 512) fds[count++] = fd; else { overflow = 1; break; }
        }
        closedir(d);
        if (!overflow) { for (int i = 0; i < count; i++) close(fds[i]); return; }
    }
    long lim = sysconf(_SC_OPEN_MAX);
    if (lim < 0 || lim > 4096) lim = 4096;
    for (int fd = 3; fd < lim; fd++) if (fd != exec_w && !in_list(fd, keep, keep_n)) close(fd);
}

static void *watch_fn(void *arg) {
    struct watch_ctx *ctx = (struct watch_ctx *)arg; char ch;
    while (read(ctx->pipe_fd, &ch, 1) < 0 && errno == EINTR) {}
    if (getpgrp() == ctx->group) killpg(ctx->group, SIGKILL);
    _exit(127);
}

int main(int argc, char **argv) {
    if (argc < 9 || strcmp(argv[7], "--") != 0 || !argv[8] || !argv[8][0]) _exit(127);
    int owner = 0, pipe_fd = -1, error_fd = -1, lease_fd = -1, status_fd = -1;
    int *inherited = NULL; size_t inherited_n = 0;
    if (parse_int(argv[1], 1, &owner) != 0 || parse_int(argv[2], 0, &pipe_fd) != 0 ||
        parse_int(argv[3], 0, &error_fd) != 0 || parse_int(argv[4], -1, &lease_fd) != 0 ||
        parse_csv(argv[5], &inherited, &inherited_n) != 0 || parse_int(argv[6], -1, &status_fd) != 0) _exit(127);
    (void)lease_fd;
    pid_t group = getpid(); struct pollfd pfd = { pipe_fd, POLLIN, 0 };
    if (getpgrp() != group || getppid() != (pid_t)owner || poll(&pfd, 1, 0) != 0) _exit(127);
    int exec_pipe[2];
    if (pipe(exec_pipe) != 0) { write_err(error_fd, errno ? errno : EIO); _exit(127); }
    set_cloexec(exec_pipe[0], 1); set_cloexec(exec_pipe[1], 1);
    pid_t child = fork();
    if (child < 0) { write_err(error_fd, errno ? errno : EIO); _exit(127); }
    if (child == 0) {
        close(exec_pipe[0]);
        static const int sigs[] = { SIGPIPE, SIGQUIT, SIGINT, SIGTERM, SIGHUP };
        for (size_t i = 0; i < sizeof(sigs) / sizeof(sigs[0]); i++) signal(sigs[i], SIG_DFL);
        close_extra_fds(inherited, inherited_n, exec_pipe[1]);
        execvp(argv[8], &argv[8]);
        int err = errno ? errno : EIO; (void)write_all(exec_pipe[1], &err, sizeof(err)); _exit(127);
    }
    free(inherited); close(exec_pipe[1]);
    int err = 0; ssize_t got = 0;
    while ((size_t)got < sizeof(err)) {
        ssize_t r = read(exec_pipe[0], ((char *)&err) + got, sizeof(err) - (size_t)got);
        if (r < 0) { if (errno == EINTR) continue; err = EIO; got = (ssize_t)sizeof(err); break; }
        if (r == 0) break;
        got += r;
    }
    close(exec_pipe[0]);
    if (got > 0) {
        if ((size_t)got != sizeof(err) || err <= 0) err = EIO;
        write_err(error_fd, err); while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {} _exit(127);
    }
    struct watch_ctx ctx = { group, pipe_fd }; pthread_t watcher;
    if (pthread_create(&watcher, NULL, watch_fn, &ctx) != 0) {
        write_err(error_fd, EIO); if (getpgrp() == group) killpg(group, SIGKILL); _exit(127);
    }
    (void)write_all(error_fd, "R", 1); close(error_fd);
    int wstatus = 0; while (waitpid(child, &wstatus, 0) < 0 && errno == EINTR) {}
    int rc = WIFEXITED(wstatus) ? WEXITSTATUS(wstatus) : (WIFSIGNALED(wstatus) ? -WTERMSIG(wstatus) : 127);
    if (status_fd >= 0) {
        close(1); close(2); char buf[32]; int len = snprintf(buf, sizeof(buf), "C%d", rc);
        if (len > 0) (void)write_all(status_fd, buf, (size_t)len);
        close(status_fd); pthread_join(watcher, NULL); _exit(127);
    }
    if (rc < 0) {
        int sig = -rc; sigset_t mask; sigemptyset(&mask); sigaddset(&mask, sig);
        sigprocmask(SIG_UNBLOCK, &mask, NULL);
        if (sig != SIGKILL && sig != SIGSTOP) signal(sig, SIG_DFL);
        kill(getpid(), sig);
    }
    _exit(rc >= 0 ? rc : 127);
}
"""

_SOURCE_HASH = hashlib.sha256(_GUARDIAN_C_SOURCE.encode("utf-8")).hexdigest()[:12]
_LOCK = threading.Lock()
_MEMO: dict[tuple[str, str], str | None] = {}


def _compile_guardian(compiler: str, cache_path: Path) -> str | None:
    cache_dir = cache_path.parent
    if cache_dir.is_symlink() or cache_path.is_symlink():
        return None
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    if cache_path.is_file() and os.access(cache_path, os.X_OK):
        return str(cache_path)
    stamp = f"{os.getpid()}.{time.monotonic_ns()}"
    src_path = cache_dir / f".process_guardian_{_SOURCE_HASH}.{stamp}.c"
    tmp_bin = cache_dir / f".process_guardian_{_SOURCE_HASH}.{stamp}.bin"
    try:
        src_path.write_text(_GUARDIAN_C_SOURCE, encoding="utf-8")
        proc = subprocess.run(  # noqa: S603 - fixed local compiler invocation
            [compiler, "-O2", "-Wall", "-Wextra", "-pthread", str(src_path), "-o", str(tmp_bin)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not tmp_bin.is_file():
            return None
        os.chmod(tmp_bin, 0o700)
        os.replace(tmp_bin, cache_path)
        return str(cache_path)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        src_path.unlink(missing_ok=True)
        tmp_bin.unlink(missing_ok=True)


def get_native_guardian_executable() -> str | None:
    """Return path to the cached compiled POSIX guardian binary, or ``None``."""
    if os.name != "posix" or os.environ.get("KINOCUT_NATIVE_GUARDIAN", "1") == "0":
        return None
    compiler = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if not compiler:
        return None
    cache_path = crush_home() / "cache" / f"process_guardian_{_SOURCE_HASH}"
    key = (str(cache_path), compiler)
    with _LOCK:
        if key in _MEMO:
            cached = _MEMO[key]
            if cached is None or (os.path.isfile(cached) and os.access(cached, os.X_OK)):
                return cached
        built = _compile_guardian(compiler, cache_path)
        _MEMO[key] = built
        return built
