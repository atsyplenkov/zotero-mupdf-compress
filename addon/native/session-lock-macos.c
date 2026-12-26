/* SPDX-License-Identifier: AGPL-3.0-or-later */
#define _DARWIN_C_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/acl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static int private_entry(int fd, mode_t mode)
{
    struct stat st;
    if (fstat(fd, &st) || st.st_uid != geteuid() || (st.st_mode & 07777) != mode)
        return 0;
    if (mode == 0600 && (!S_ISREG(st.st_mode) || st.st_nlink != 1))
        return 0;
    /* An inherited allow entry can grant access beyond the Unix mode bits. */
    acl_t acl = acl_get_fd(fd);
    if (!acl)
        return errno == ENOENT;
    acl_entry_t entry;
    int empty = acl_get_entry(acl, ACL_FIRST_ENTRY, &entry) == -1 && errno == EINVAL;
    acl_free(acl);
    return empty;
}

int main(int argc, char **argv)
{
    if (argc != 2 || argv[1][0] != '/')
        return 1;
    int parent = open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    char *cursor = argv[1] + 1;
    char *name;
    for (;;) {
        name = strsep(&cursor, "/");
        if (parent < 0 || !*name || !strcmp(name, ".") || !strcmp(name, ".."))
            return 1;
        if (!cursor)
            break;
        int next = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(parent);
        parent = next;
        if (!strcmp(name, "mupdf-compress-v1") && !private_entry(parent, 0700))
            return 1;
    }
    /* Keep the directory locked even as cleanup unlinks the last file. */
    if (!private_entry(parent, 0700) || flock(parent, LOCK_EX | LOCK_NB))
        return 1;
    int fd = openat(parent, name, O_CREAT | O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
    if (fd < 0 || !private_entry(fd, 0600) || flock(fd, LOCK_EX | LOCK_NB))
        return 1;
    if (fputs("LOCKED\n", stdout) == EOF || fflush(stdout))
        return 1;
    char buffer[256];
    ssize_t count;
    do {
        count = read(STDIN_FILENO, buffer, sizeof(buffer));
    } while (count > 0 || (count < 0 && errno == EINTR));
    return count < 0;
}
