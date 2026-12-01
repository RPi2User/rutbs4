# Concurrency of a write and a restore on the LTO-3

What runs at the same time while a tape is written and restored. The charts are made from the job journal with
[journal_to_gantt.py](../journal_to_gantt.md); time starts at 0, files are numbered in tape order.

Setup: IBM ULTRIUM-TD3 (LTO-3, native 80 MB/s), 18 files of 50 GiB in total (file 1 = 20 GiB, 2 and 3 = 5 GiB, 4 to 8 =
2 GiB, 9 to 18 = 1 GiB), thread limit 2, one HDD as source and target, drive reserved. The round trip was byte
identical.

## Write: 16 min 32 s

The drive waits 2 min 12 s for the checksum of file 1, which runs alone (an idle drive is fed first). From then on it
is never idle: 0 s between the files, at most two checksums run next to it. The 20 GiB file goes at 79.7 MB/s, the
native rate.

```mermaid
gantt
    title Write, 18 files 50 GiB, LTO-3, 2 threads, one HDD
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:02
    write file 1 :00:02:12, 00:06:42
    write file 2 :00:06:42, 00:07:51
    write file 3 :00:07:51, 00:09:12
    write file 4 :00:09:12, 00:09:44
    write file 5 :00:09:44, 00:10:20
    write file 6 :00:10:20, 00:10:52
    write file 7 :00:10:52, 00:11:29
    write file 8 :00:11:29, 00:12:01
    write file 9 :00:12:01, 00:12:21
    write file 10 :00:12:21, 00:12:40
    write file 11 :00:12:40, 00:13:03
    write file 12 :00:13:03, 00:13:26
    write file 13 :00:13:26, 00:13:45
    write file 14 :00:13:45, 00:14:09
    write file 15 :00:14:09, 00:14:32
    write file 16 :00:14:32, 00:14:51
    write file 17 :00:14:51, 00:15:08
    write file 18 :00:15:08, 00:15:27
    write last toc :00:15:27, 00:15:29
    rewind :00:15:29, 00:16:13
    eject :00:16:13, 00:16:32
    section CPU
    checksum file 1 :00:00:00, 00:02:12
    checksum file 2 :00:02:12, 00:04:07
    checksum file 3 :00:02:12, 00:04:00
    checksum file 4 :00:04:00, 00:04:49
    checksum file 5 :00:04:07, 00:04:47
    checksum file 6 :00:04:47, 00:05:34
    checksum file 7 :00:04:49, 00:05:27
    checksum file 8 :00:05:27, 00:06:04
    checksum file 9 :00:05:34, 00:05:53
    checksum file 10 :00:05:53, 00:06:15
    checksum file 11 :00:06:04, 00:06:23
    checksum file 12 :00:06:15, 00:06:31
    checksum file 13 :00:06:23, 00:06:42
    checksum file 14 :00:06:31, 00:06:46
    checksum file 15 :00:06:42, 00:07:03
    checksum file 16 :00:06:46, 00:07:02
    checksum file 17 :00:07:02, 00:07:23
    checksum file 18 :00:07:03, 00:07:22
```

## Restore: 15 min 41 s

The checksum is made in the read pipe (`... | tee file | openssl sha256 -r`). The tape reads without a gap (20 GiB in
4 min 40 s, 77 MB/s); the checks after the trailing TOC read nothing, the bars at the end are only that. Only the tape
step touches the disk, one stream at a time. The bars of a second at the begin are the leading TOC and the rewinds.

A restore that read every file a second time for its checksum took 47 min 20 s on the same tape: two readers on one HDD,
at 44 and 37 MB/s.

```mermaid
gantt
    title Restore, 50 GiB, 2 threads, checksum in the stream
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    read file 1 :00:00:00, 00:04:40
    read file 2 :00:04:40, 00:06:06
    read file 3 :00:06:06, 00:07:32
    read file 4 :00:07:32, 00:08:18
    read file 5 :00:08:18, 00:09:02
    read file 6 :00:09:02, 00:09:47
    read file 7 :00:09:47, 00:10:32
    read file 8 :00:10:32, 00:11:16
    read file 9 :00:11:16, 00:11:39
    read file 10 :00:11:39, 00:12:01
    read file 11 :00:12:01, 00:12:23
    read file 12 :00:12:23, 00:12:45
    read file 13 :00:12:45, 00:13:07
    read file 14 :00:13:07, 00:13:29
    read file 15 :00:13:29, 00:13:51
    read file 16 :00:13:51, 00:14:13
    read file 17 :00:14:13, 00:14:35
    read file 18 :00:14:35, 00:14:59
    read :00:14:59, 00:15:00
    rewind :00:14:59, 00:15:40
    section CPU
    true :00:14:59, 00:15:00
    validate file 1 :00:14:59, 00:15:00
    validate file 2 :00:14:59, 00:15:00
    validate file 3 :00:14:59, 00:15:00
    validate file 4 :00:14:59, 00:15:00
    validate file 5 :00:14:59, 00:15:00
    validate file 6 :00:14:59, 00:15:00
    validate file 7 :00:14:59, 00:15:00
    validate file 8 :00:14:59, 00:15:00
    validate file 9 :00:14:59, 00:15:00
    validate file 10 :00:14:59, 00:15:00
    validate file 11 :00:14:59, 00:15:00
    validate file 12 :00:14:59, 00:15:00
    validate file 13 :00:14:59, 00:15:00
    validate file 14 :00:14:59, 00:15:00
    validate file 15 :00:14:59, 00:15:00
    validate file 16 :00:14:59, 00:15:00
    validate file 17 :00:14:59, 00:15:00
    validate file 18 :00:14:59, 00:15:00
    true :00:15:40, 00:15:41
```

## Earlier design, LTO-8

With every checksum in the leading TOC, the drive could only start after the last checksum: 214 GB in 227 files took
44 min to write and 53 min to restore, while the tape alone needs about 16 min.
