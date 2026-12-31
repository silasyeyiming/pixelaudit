# Concurrent comparison and resident capture

By default PixelAudit compares one sample at a time and starts a new producer for each image. Both options below are opt-in. Each option changes different work.

## Compare the same batch

```sh
./pixelaudit compare --batch records -o serial
./pixelaudit compare --batch records --workers 4 --memory-mib 512 -o parallel
```

Compare the two directories using the same policies, original images and preview settings. For a recheck, the original candidate can also be recomputed in bounded windows. The allowed worker count is 1–64. Windows are limited by the largest pair of declared traces including inactive attachments, NPY headers, scanline workspace, percentile tails and thread overhead. The optional budget covers the in-flight sample window. It excludes producers, OS file cache, final output, retained previews and other process state. It does not impose an OS-level memory limit. The default concurrent budget is at most 1 GiB, also capped at half the estimated available memory. Linux checks MemAvailable and common cgroup limits. Other hosts use a conservative 512 MiB ceiling. A window may shrink to one. An explicit budget unable to hold one sample fails with exit 2. Omit both options to use the original serial path. Each worker uses the same ordered per-sample scan. Results, previews and side effects are applied in report order.

## Start two trusted, deterministic producers

Build the supplied C++17/libpng example. Use a new images folder containing same-size RGB8 PNGs and set width and height accordingly. These examples do not resize images. Inspect both programs and their dependencies before authorizing them.

```sh
./examples/build.sh ./candidate
./pixelaudit pair --images pictures --width 640 --height 640 \
  --ref-program ./examples/reference.py --cand-program ./candidate \
  --resident --workers 4 --timeout 120 -o measured
```

Only opt in if both programs support resident/1. Each side uses its own set of processes. The standalone capture command can also opt in. CI uses its original isolated mode. Never enable worker reuse for stateful, nondeterministic, interactive or untrusted code. Limit stdout to the protocol. The optional adapters in adapters/python/pixelaudit_resident.py and adapters/cpp/pixelaudit_resident.hpp call a synchronous producer once per request with a fresh Live instance. Do not retain request-specific state, run concurrent requests in that process, or leave background writers alive.

The launcher sets PIXELAUDIT_RESIDENT=1 only when requested. A producer writes READY, a tab, pixelaudit.resident/1 and LF. Each UTF-8 input line has eight tab-separated fields in this order. RUN, one-based sequence, case ID, unique challenge, source SHA-256, scope (input or default), absolute input path, empty snapshot directory. Reject malformed frames. The maximum request is 4096 bytes including LF. Write fresh Live v2 receipts and arrays, close all files, then reply DONE followed by the same sequence, case ID, challenge and source hash, separated by tabs and terminated by LF. Flush once per frame. Exit successfully on EOF. The launcher independently checks source bytes, complete arrays, receipts, and executable digests. It replays the first case once in a fresh directory at the end, including for one-image suites. The replay is separately bound as resident_check in capture.json. Each sample is then recaptured once in its own new process through the ordinary one-image interface, in reverse order. Every stage, geometry and model input metadata must agree. Keep the full capture including independent challenges in resident_replays. The total is 2N+1 requests and N+1 process starts per side. This detects stale per-process state that a second resident session might repeat. It does not authenticate the producer or isolate shared external state. The extra checks can make the opt-in mode slower.

Handshake, each request, and final shutdown each have a timeout. During resident capture SIGINT, SIGHUP and SIGTERM request cleanup. A forced kill or a subprocess outside the producer process group may require manual cleanup. For a crash, late reply, wrong identifier, inconsistent replay or incomplete required input, the launcher discards the uncommitted capture. Fix the producer and run again in a fresh directory. There is no silent fallback or automatic reuse after failure. For partial stage evidence check the formal report status before making a decision.

## 使用建议

默认每图启动独立程序，逐样本串行比较。明确指定 `--workers 4` 后，按内存估算缩小在途数量，保留样本排序、并列峰值与浮点累加次序。`--memory-mib` 约束在途样本估算，不能约束模型、常驻程序与完整报告的总内存。

`--resident` 仅用于可信、确定性且两端均支持协议的采集器。每个请求保留独立编号、目录、摘要和时限，重复首例后，逆序逐图启动独立进程，用默认单图接口复验实采。每端总请求 2N+1 次，共启动 N+1 个进程。额外核验有可能增加耗时。此检查不能排除任意隐藏状态。丢失回执、错序或崩溃均拒绝本次采集。失败后应从新目录重新启动，必要时使用默认逐图隔离。优化收益取决于实际读盘、初始化和比较成本，请用相同数据、同一检查范围独立复测。
