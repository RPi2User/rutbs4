# Concurrency of write and restore

How the drive, the checksums and the source share the time of a job, and what the thread limit changes. The charts
are made from the job journal with [journal_to_gantt.py](../journal_to_gantt.md); time starts at 0, files are numbered
in tape order. `TAPE` is the drive, `CPU` the checksums and the compares.

## Setup

| | LTO-3 | LTO-8 |
|---|---|---|
| Drive | IBM ULTRIUM-TD3, native 80 MB/s | IBM ULT3580-HH8 (half height), nominal 300 MB/s |
| Source and restore target | one HDD (Seagate ST3500418AS), ext4 | RAID 0 of four HDDs (HGST HUS724040AL), LUKS, ext4 |
| Thread limit | 2 | 2 and 4 |

- Data: 50 GiB of incompressible data in 18 files: 1 × 20 GiB, 2 × 5 GiB, 5 × 2 GiB, 10 × 1 GiB.
- Default request: SHA256, AES256CBC, block size 128K.
- **The page cache of every source file was emptied before each run** (`dd if=<file> iflag=nocache count=0`), so
  every byte came from the disks.
- Every restore was byte identical to the source.

## Results

| Run | Duration | Drive waits for the first file | Gaps between files | Rate of file 1 | Average rate while writing or reading |
|-----|----------|--------------------------------|--------------------|----------------|------------------------------|
| LTO-3, write, 2 threads | 19:01 | 176 s | 3, 142 s in total (22 to 62 s) | 77 MB/s | 69 MB/s |
| LTO-3, restore | 15:55 | — | none | 78 MB/s | 59 MB/s |
| LTO-8, write, 2 threads | 7:09 | 47 s | none | 245 MB/s | 197 MB/s |
| LTO-8, write, 4 threads | 8:18 | 47 s | none | 146 MB/s | 157 MB/s |
| LTO-8, restore, 2 threads | 6:46 | — | none | 101 MB/s | 132 MB/s |
| LTO-8, restore, 4 threads | 5:02 | — | none | 197 MB/s | 178 MB/s |

Durations include the rewinds: after a write 43 s on the LTO-3 and 106 s on the LTO-8. After a restore the LTO-8
reports its rewind done at once.

## Findings

- **The drive starts when the largest file is checksummed**, whatever the thread limit: a drive that waits for data
  is fed alone, so only that checksum runs (176 s on the HDD, 47 s on the RAID).
- **The source must deliver about twice the tape rate.** Every byte is read twice, once for its checksum and once
  into the tape pipe. The RAID does: with 2 threads the LTO-8 never waits. The single HDD does not: two checksums and
  the tape stream seek against each other, the drive waits three times for data, and the rate of a file falls to
  47 MB/s. The drive stops and starts, which wears drive and tape.
- **More threads than the source can serve slow the tape down.** On the RAID, 4 threads did not finish the checksums
  earlier (181 s instead of 161 s) but took bandwidth from the tape stream: file 1 went at 146 instead of 245 MB/s,
  and the write took 8:18 instead of 7:09. The thread limit fits the checksums to the source; it is not a speed knob.
- **A restore is one stream.** Read, decryption and checksum are one pipe on the drive; the thread limit takes no
  part in it, and every file is read once. The restore target must write at the tape rate: the HDD took 43 to
  78 MB/s. The two LTO-8 restores differ (5:02 and 6:46) for reasons other than the thread limit; the RAID belongs to
  a host in production.

| Drive | Native rate | Source of a write | Target of a restore |
|-------|-------------|-------------------|---------------------|
| LTO-3 | 80 MB/s | ≈ 160 MB/s | ≈ 80 MB/s |
| LTO-8 half height | 300 MB/s | ≈ 600 MB/s | ≈ 300 MB/s |
| LTO-8 | 360 MB/s | ≈ 720 MB/s | ≈ 360 MB/s |
| LTO-9 | 400 MB/s | ≈ 800 MB/s | ≈ 400 MB/s |

tbkd needs no space beyond the data: there is no spool and no encrypted copy.

## LTO-3, one HDD

The failed `read_attributes` is the cartridge memory, which the `aic79xx` HBA cannot reach.

```mermaid
gantt
    title LTO-3, one HDD, write, 2 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :crit, 00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:02
    write file 1 :00:02:56, 00:07:34
    write file 2 :00:08:36, 00:09:47
    write file 3 :00:09:47, 00:11:07
    write file 4 :00:11:07, 00:11:37
    write file 5 :00:11:37, 00:12:09
    write file 6 :00:12:32, 00:12:59
    write file 7 :00:12:59, 00:13:35
    write file 8 :00:14:33, 00:15:00
    write file 9 :00:15:00, 00:15:20
    write file 10 :00:15:20, 00:15:36
    write file 11 :00:15:36, 00:15:56
    write file 12 :00:15:56, 00:16:12
    write file 13 :00:16:12, 00:16:31
    write file 14 :00:16:31, 00:16:54
    write file 15 :00:16:54, 00:17:17
    write file 16 :00:17:17, 00:17:36
    write file 17 :00:17:36, 00:17:59
    write file 18 :00:17:59, 00:18:15
    write last toc :00:18:15, 00:18:18
    rewind :00:18:18, 00:19:01
    section CPU
    checksum file 1 :00:00:00, 00:02:56
    checksum file 2 :00:02:56, 00:08:36
    checksum file 3 :00:02:56, 00:08:36
    checksum file 4 :00:08:36, 00:10:32
    checksum file 5 :00:08:36, 00:10:32
    checksum file 6 :00:10:32, 00:12:32
    checksum file 7 :00:10:32, 00:12:32
    checksum file 8 :00:12:32, 00:14:33
    checksum file 9 :00:12:32, 00:13:31
    checksum file 10 :00:13:31, 00:14:33
    checksum file 11 :00:14:33, 00:15:14
    checksum file 12 :00:14:33, 00:15:15
    checksum file 13 :00:15:14, 00:15:56
    checksum file 14 :00:15:15, 00:15:57
    checksum file 15 :00:15:56, 00:16:37
    checksum file 16 :00:15:57, 00:16:38
    checksum file 17 :00:16:37, 00:17:16
    checksum file 18 :00:16:38, 00:17:16
```

```mermaid
gantt
    title LTO-3, one HDD, restore
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :crit, 00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    read file 1 :00:00:00, 00:04:37
    read file 2 :00:04:37, 00:06:01
    read file 3 :00:06:01, 00:07:25
    read file 4 :00:07:25, 00:08:11
    read file 5 :00:08:11, 00:08:58
    read file 6 :00:08:58, 00:09:45
    read file 7 :00:09:45, 00:10:32
    read file 8 :00:10:32, 00:11:19
    read file 9 :00:11:19, 00:11:43
    read file 10 :00:11:43, 00:12:06
    read file 11 :00:12:06, 00:12:29
    read file 12 :00:12:29, 00:12:52
    read file 13 :00:12:52, 00:13:15
    read file 14 :00:13:15, 00:13:38
    read file 15 :00:13:38, 00:14:02
    read file 16 :00:14:02, 00:14:25
    read file 17 :00:14:25, 00:14:48
    read file 18 :00:14:48, 00:15:13
    read last toc :00:15:13, 00:15:14
    rewind :00:15:13, 00:15:55
    section CPU
    check last toc :00:15:13, 00:15:14
    validate file 1 :00:15:13, 00:15:14
    validate file 2 :00:15:13, 00:15:14
    validate file 3 :00:15:13, 00:15:14
    validate file 4 :00:15:13, 00:15:14
    validate file 5 :00:15:13, 00:15:14
    validate file 6 :00:15:13, 00:15:14
    validate file 7 :00:15:13, 00:15:14
    validate file 8 :00:15:13, 00:15:14
    validate file 9 :00:15:14, 00:15:15
    validate file 10 :00:15:14, 00:15:15
    validate file 11 :00:15:14, 00:15:15
    validate file 12 :00:15:14, 00:15:15
    validate file 13 :00:15:14, 00:15:15
    validate file 14 :00:15:14, 00:15:15
    validate file 15 :00:15:14, 00:15:15
    validate file 16 :00:15:14, 00:15:15
    validate file 17 :00:15:14, 00:15:15
    validate file 18 :00:15:14, 00:15:15
    close :00:15:55, 00:15:56
```

## LTO-8, RAID 0

```mermaid
gantt
    title LTO-8, RAID 0, write, 2 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:04
    write file 1 :00:00:47, 00:02:14
    write file 2 :00:02:14, 00:02:37
    write file 3 :00:02:37, 00:03:00
    write file 4 :00:03:00, 00:03:12
    write file 5 :00:03:12, 00:03:23
    write file 6 :00:03:23, 00:03:35
    write file 7 :00:03:35, 00:03:47
    write file 8 :00:03:47, 00:03:59
    write file 9 :00:03:59, 00:04:07
    write file 10 :00:04:07, 00:04:15
    write file 11 :00:04:15, 00:04:23
    write file 12 :00:04:23, 00:04:31
    write file 13 :00:04:31, 00:04:39
    write file 14 :00:04:39, 00:04:47
    write file 15 :00:04:47, 00:04:55
    write file 16 :00:04:55, 00:05:03
    write file 17 :00:05:03, 00:05:11
    write file 18 :00:05:11, 00:05:19
    write last toc :00:05:19, 00:05:22
    rewind :00:05:22, 00:07:09
    section CPU
    checksum file 1 :00:00:00, 00:00:47
    checksum file 2 :00:00:47, 00:01:24
    checksum file 3 :00:00:47, 00:01:24
    checksum file 4 :00:01:24, 00:01:38
    checksum file 5 :00:01:24, 00:01:38
    checksum file 6 :00:01:38, 00:01:55
    checksum file 7 :00:01:38, 00:01:55
    checksum file 8 :00:01:55, 00:02:12
    checksum file 9 :00:01:55, 00:02:04
    checksum file 10 :00:02:04, 00:02:12
    checksum file 11 :00:02:12, 00:02:18
    checksum file 12 :00:02:12, 00:02:19
    checksum file 13 :00:02:18, 00:02:26
    checksum file 14 :00:02:19, 00:02:27
    checksum file 15 :00:02:26, 00:02:32
    checksum file 16 :00:02:27, 00:02:33
    checksum file 17 :00:02:32, 00:02:40
    checksum file 18 :00:02:33, 00:02:40
```

```mermaid
gantt
    title LTO-8, RAID 0, write, 4 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:04
    write file 1 :00:00:47, 00:03:14
    write file 2 :00:03:14, 00:03:36
    write file 3 :00:03:36, 00:03:59
    write file 4 :00:03:59, 00:04:11
    write file 5 :00:04:11, 00:04:22
    write file 6 :00:04:22, 00:04:44
    write file 7 :00:04:44, 00:04:56
    write file 8 :00:04:56, 00:05:07
    write file 9 :00:05:07, 00:05:16
    write file 10 :00:05:16, 00:05:24
    write file 11 :00:05:24, 00:05:32
    write file 12 :00:05:32, 00:05:40
    write file 13 :00:05:40, 00:05:48
    write file 14 :00:05:48, 00:05:56
    write file 15 :00:05:56, 00:06:04
    write file 16 :00:06:04, 00:06:12
    write file 17 :00:06:12, 00:06:20
    write file 18 :00:06:20, 00:06:28
    write last toc :00:06:28, 00:06:31
    rewind :00:06:31, 00:08:18
    section CPU
    checksum file 1 :00:00:00, 00:00:47
    checksum file 2 :00:00:47, 00:02:07
    checksum file 3 :00:00:47, 00:02:08
    checksum file 4 :00:00:47, 00:01:18
    checksum file 5 :00:00:47, 00:01:18
    checksum file 6 :00:01:18, 00:01:47
    checksum file 7 :00:01:18, 00:01:48
    checksum file 8 :00:01:47, 00:02:30
    checksum file 9 :00:01:48, 00:02:10
    checksum file 10 :00:02:07, 00:02:29
    checksum file 11 :00:02:08, 00:02:29
    checksum file 12 :00:02:10, 00:02:31
    checksum file 13 :00:02:29, 00:02:50
    checksum file 14 :00:02:29, 00:02:51
    checksum file 15 :00:02:30, 00:02:51
    checksum file 16 :00:02:31, 00:02:52
    checksum file 17 :00:02:50, 00:03:01
    checksum file 18 :00:02:51, 00:03:01
```

```mermaid
gantt
    title LTO-8, RAID 0, restore, 2 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    read file 1 :00:00:00, 00:03:32
    read file 2 :00:03:32, 00:04:05
    read file 3 :00:04:05, 00:04:38
    read file 4 :00:04:38, 00:04:58
    read file 5 :00:04:58, 00:05:10
    read file 6 :00:05:10, 00:05:22
    read file 7 :00:05:22, 00:05:35
    read file 8 :00:05:35, 00:05:46
    read file 9 :00:05:46, 00:05:50
    read file 10 :00:05:50, 00:05:54
    read file 11 :00:05:54, 00:05:59
    read file 12 :00:05:59, 00:06:03
    read file 13 :00:06:03, 00:06:11
    read file 14 :00:06:11, 00:06:19
    read file 15 :00:06:19, 00:06:28
    read file 16 :00:06:28, 00:06:36
    read file 17 :00:06:36, 00:06:40
    read file 18 :00:06:40, 00:06:46
    read last toc :00:06:46, 00:06:47
    rewind :00:06:46, 00:06:47
    section CPU
    check last toc :00:06:46, 00:06:47
    validate file 1 :00:06:46, 00:06:47
    validate file 2 :00:06:46, 00:06:47
    validate file 3 :00:06:46, 00:06:47
    validate file 4 :00:06:46, 00:06:47
    validate file 5 :00:06:46, 00:06:47
    validate file 6 :00:06:46, 00:06:47
    validate file 7 :00:06:46, 00:06:47
    validate file 8 :00:06:46, 00:06:47
    validate file 9 :00:06:46, 00:06:47
    validate file 10 :00:06:46, 00:06:47
    validate file 11 :00:06:46, 00:06:47
    validate file 12 :00:06:46, 00:06:47
    validate file 13 :00:06:46, 00:06:47
    validate file 14 :00:06:46, 00:06:47
    validate file 15 :00:06:46, 00:06:47
    validate file 16 :00:06:46, 00:06:47
    validate file 17 :00:06:46, 00:06:47
    validate file 18 :00:06:46, 00:06:47
    close :00:06:46, 00:06:47
```

```mermaid
gantt
    title LTO-8, RAID 0, restore, 4 threads
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    read_attributes :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read first toc :00:00:00, 00:00:01
    read file 1 :00:00:00, 00:01:48
    read file 2 :00:01:48, 00:02:21
    read file 3 :00:02:21, 00:02:54
    read file 4 :00:02:54, 00:03:13
    read file 5 :00:03:13, 00:03:22
    read file 6 :00:03:22, 00:03:32
    read file 7 :00:03:32, 00:03:50
    read file 8 :00:03:50, 00:04:01
    read file 9 :00:04:01, 00:04:05
    read file 10 :00:04:05, 00:04:09
    read file 11 :00:04:09, 00:04:14
    read file 12 :00:04:14, 00:04:18
    read file 13 :00:04:18, 00:04:26
    read file 14 :00:04:26, 00:04:34
    read file 15 :00:04:34, 00:04:38
    read file 16 :00:04:38, 00:04:42
    read file 17 :00:04:42, 00:04:51
    read file 18 :00:04:51, 00:05:01
    read last toc :00:05:01, 00:05:02
    rewind :00:05:01, 00:05:02
    section CPU
    check last toc :00:05:02, 00:05:03
    validate file 1 :00:05:02, 00:05:03
    validate file 2 :00:05:02, 00:05:03
    validate file 3 :00:05:02, 00:05:03
    validate file 4 :00:05:02, 00:05:03
    validate file 5 :00:05:02, 00:05:03
    validate file 6 :00:05:02, 00:05:03
    validate file 7 :00:05:02, 00:05:03
    validate file 8 :00:05:02, 00:05:03
    validate file 9 :00:05:02, 00:05:03
    validate file 10 :00:05:02, 00:05:03
    validate file 11 :00:05:02, 00:05:03
    validate file 12 :00:05:02, 00:05:03
    validate file 13 :00:05:02, 00:05:03
    validate file 14 :00:05:02, 00:05:03
    validate file 15 :00:05:02, 00:05:03
    validate file 16 :00:05:02, 00:05:03
    validate file 17 :00:05:02, 00:05:03
    validate file 18 :00:05:02, 00:05:03
    close :00:05:02, 00:05:03
```
