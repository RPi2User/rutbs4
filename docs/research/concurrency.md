# Concurrency of write and restore

How the job scheduler ([Job](../backend/Job.md)) lets the drive and the checksums overlap, and what the thread limit
changes. The charts are made from the job journal with [journal_to_gantt.py](../journal_to_gantt.md): time starts at
0, files are numbered in tape order, `TAPE` is the drive, `CPU` the checksums and compares.

## Conditions

- 5 files, 28 GiB: 16, 4, 4, 2 and 2 GiB, written largest first. Default request: SHA256, AES256CBC, block size 128K.
- An LTO-3 (IBM ULTRIUM-TD3) and an LTO-8 (IBM ULT3580-HH8). Source and restore target deliver more than the drive
  needs; the page cache of every source file was emptied before each run. Every restore was byte identical.
- The closing rewind is not drawn: how long it takes depends on where the end of the data lies on the tape. The
  durations contain the mean of all measured rewinds from the end of the data instead: 78 s on the LTO-3, 63 s on
  the LTO-8.

| Run | Duration | Drive starts file 1 after | All checksums done after | Gaps between files |
|-----|----------|---------------------------|--------------------------|--------------------|
| LTO-3, write, 2 threads | 9:06 | 55 s | 78 s | none |
| LTO-3, write, 4 threads | 9:07 | 56 s | 75 s | none |
| LTO-3, restore | 7:42 | — | in the read | none |
| LTO-8, write, 2 threads | 3:52 | 34 s | 77 s | none |
| LTO-8, write, 4 threads | 3:52 | 34 s | 82 s | none |
| LTO-8, restore | 3:52 | — | in the read | none |

## What the scheduler does

- **Write.** The leading TOC goes to tape at once; it waits for no checksum. Then the drive waits for the checksum of
  file 1, the largest. While a drive waits for its data, only what it needs may start, so this checksum runs alone,
  whatever the thread limit.
- As soon as file 1 streams, the other checksums start, up to the thread limit: two at a time with 2 threads, all four
  at once with 4. They run ahead of the drive and are done long before it reaches their files. The drive writes file
  after file in queue order without a gap, then the trailing TOC with every checksum.
- **The thread limit changes when the checksums finish, not how long the job takes**, as long as the source keeps up.
  It exists to fit the checksums to a source that cannot serve them and the tape stream at once.
- **Restore.** One tape step per file: read, decrypt and checksum are one pipe, so the checksum is ready when the file
  is on disk. The thread limit takes no part (LTO-3: 7:42 with 2 threads, 7:44 with 4). The values to compare are
  only in the trailing TOC, so the compares run after it, as one step.
- The red bar at the beginning of the LTO-3 charts is the read of the cartridge memory, which the HBA of that host
  cannot reach. It fails and changes nothing.

## LTO-3

```mermaid
gantt
    title LTO-3, write, 2 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :crit, 00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:03
    write file 1 :00:00:55, 00:04:36
    write file 2 :00:04:36, 00:05:37
    write file 3 :00:05:37, 00:06:39
    write file 4 :00:06:39, 00:07:11
    write file 5 :00:07:11, 00:07:46
    write last toc :00:07:46, 00:07:48
    section CPU
    checksum file 1 :00:00:00, 00:00:55
    checksum file 2 :00:00:55, 00:01:10
    checksum file 3 :00:00:55, 00:01:10
    checksum file 4 :00:01:10, 00:01:17
    checksum file 5 :00:01:10, 00:01:17
```

```mermaid
gantt
    title LTO-3, write, 4 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :crit, 00:00:00, 00:00:01
    rewind :00:00:00, 00:00:02
    read first toc :00:00:02, 00:00:03
    rewind :00:00:02, 00:00:03
    rewind :00:00:02, 00:00:03
    write first toc :00:00:02, 00:00:04
    write file 1 :00:00:56, 00:04:37
    write file 2 :00:04:37, 00:05:38
    write file 3 :00:05:38, 00:06:40
    write file 4 :00:06:40, 00:07:12
    write file 5 :00:07:12, 00:07:47
    write last toc :00:07:47, 00:07:49
    section CPU
    checksum file 1 :00:00:02, 00:00:56
    checksum file 2 :00:00:56, 00:01:15
    checksum file 3 :00:00:56, 00:01:15
    checksum file 4 :00:00:56, 00:01:07
    checksum file 5 :00:00:56, 00:01:07
```

```mermaid
gantt
    title LTO-3, restore
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :crit, 00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    read+checksum file 1 :00:00:00, 00:03:33
    read+checksum file 2 :00:03:33, 00:04:29
    read+checksum file 3 :00:04:29, 00:05:21
    read+checksum file 4 :00:05:21, 00:05:50
    read+checksum file 5 :00:05:50, 00:06:24
    read last toc :00:06:24, 00:06:25
    section CPU
    check last toc :00:06:24, 00:06:25
    compare checksums :00:06:24, 00:06:25
```

## LTO-8

```mermaid
gantt
    title LTO-8, write, 2 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:03
    write file 1 :00:00:33, 00:01:44
    write file 2 :00:01:44, 00:02:03
    write file 3 :00:02:03, 00:02:22
    write file 4 :00:02:22, 00:02:34
    write file 5 :00:02:34, 00:02:46
    write last toc :00:02:46, 00:02:49
    section CPU
    checksum file 1 :00:00:00, 00:00:33
    checksum file 2 :00:00:33, 00:01:00
    checksum file 3 :00:00:33, 00:01:00
    checksum file 4 :00:01:00, 00:01:17
    checksum file 5 :00:01:00, 00:01:17
```

```mermaid
gantt
    title LTO-8, write, 4 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:03
    write file 1 :00:00:33, 00:01:44
    write file 2 :00:01:44, 00:02:03
    write file 3 :00:02:03, 00:02:22
    write file 4 :00:02:22, 00:02:34
    write file 5 :00:02:34, 00:02:46
    write last toc :00:02:46, 00:02:49
    section CPU
    checksum file 1 :00:00:00, 00:00:33
    checksum file 2 :00:00:33, 00:01:22
    checksum file 3 :00:00:33, 00:01:22
    checksum file 4 :00:00:33, 00:01:08
    checksum file 5 :00:00:33, 00:01:08
```

```mermaid
gantt
    title LTO-8, restore
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    read+checksum file 1 :00:00:00, 00:01:23
    read+checksum file 2 :00:01:23, 00:01:58
    read+checksum file 3 :00:01:58, 00:02:16
    read+checksum file 4 :00:02:16, 00:02:35
    read+checksum file 5 :00:02:35, 00:02:49
    read last toc :00:02:49, 00:02:50
    section CPU
    check last toc :00:02:49, 00:02:50
    compare checksums :00:02:49, 00:02:50
```
