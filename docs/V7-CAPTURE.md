# 仅导出送模前输入

有两份 NPY 时先用 `pixelaudit diff ref.npy cand.npy --answer=3` 看原值。有既有批次时可直接 `pixelaudit compare --batch records -o review --summary`。快查不证明来源、色序或送模位置。已有结果目录用 `inspect` 核验后回查，构建绑定结果走 CI。只有确实需要重新采集时才执行下面的程序。

## 两个已接入的可信入口

先确认原始图片、参考方向、实际模型尺寸、两端程序及其依赖，取得执行和写盘授权。只接受静态 RGB8 PNG。这里假定目标为 640 × 640，两端消费的是 RGB、NCHW、FP32、[0, 1] 的 CPU 张量，图像阶段为 BGR、HWC、uint8。真实模型的输入约定不同，请保留原值走快查。

```bash
pixelaudit pair --images '原 图' --ref-program ./python-producer \
  --cand-program ./cpp-producer --capture-scope input -o run-input --summary
```

即使输出简单，也要检查进程码、操作状态和业务判定。0 表示当前要求的比较通过，1 有差异，2 缺证或错误。缺证可与差异并存。运行错误、空输出或输出中断不放行。仅输入通过时仍要核对实际推理输出、坐标回映和后处理。

| 参数 | 比较要求 | 给生产者的导出请求 |
|---|---|---|
| 缺省 | 仅最终输入 | 不干预原先选择 |
| `--capture-scope input` | 仅最终输入 | 请求只写最终输入 |
| `--full` | 解码、画布、实测几何和最终输入，resized 可选 | 不干预原先选择 |

末两项互斥。旧生产者可忽略请求。CLI 对收到的全部文件执行挑战、文件及回执检查，比较范围仍由策略决定。需要定位更早的差异时保留首次结果，用同一批原始图片和已确认程序单独重采。

```bash
pixelaudit pair --images '原 图' --ref-program ./python-producer \
  --cand-program ./cpp-producer --full -o run-full --summary
```

两次采集有独立的挑战和身份。保留每次的原始结果，不合并为一次采集。完整模式缺少必需阶段会给出缺证。缺少最终输入时采集直接失败，不发布半套结果。程序异常、超时、权限或空间不足均须先查原因，再决定是否另行授权重跑。生产者本身的外部副作用无法撤销。

## 估算和核对实际写入

材料或余量不明确时，先做可选的只读预检。以下命令会读取原图和所选程序，检查可执行性，不会启动程序或创建目录。请给出拟用的新输出路径。省略 `-o` 时输出盘可用量未知。

```bash
pixelaudit preflight pair --images '原 图' --ref-program ./python-producer \
  --cand-program ./cpp-producer --capture-scope input -o run-input --answer=3
```

查看 `detail.mode`、`detail.capture_scope`、`detail.capacity` 和 `detail.space`。预检通过仅表示已检查的条件满足。即使路径和摘要正确，也要另核程序可信性与运行权限。

- `required_npy_per_side` 与 `required_npy_both` 是按比较范围计算的每端、双端必需 NPY 字节数。件数见 `required_files_per_side` 和 `required_files_both`。每份数组计 128 字节头。上限为单文件 256 MiB、每端 16 GiB、每批 1,000 例。
- `full_with_canvas_sized_resize_npy_both` 假定导出全部四个阶段且 resized 与画布等大。仅输入任务也可能收到这些材料。实际尺寸及程序自用空间需要另核。
- `temporary_bytes` 按最大单张 PNG 与一例所需快照预算。完整四阶段假设见 `temporary_with_canvas_sized_resize_bytes`。采集依次运行，单例临时目录与输出目录可能在不同卷。两者同卷时按 `shared_peak_bytes` 合计，最终目录原子改名无须复制第二遍。
- `output_available_bytes` 和 `temporary_available_bytes` 为检查时各卷的可用字节。配额未知，另留回执、JSON、网页、文件系统分配和生产程序自用空间。可用量会变化。必需估算为 `INSUFFICIENT` 时拒绝执行，`UNKNOWN` 表示信息不全。估算满足也不保证运行成功。

每个成功落盘的 pair 目录另有 `capture-scope.json`。按 `suite_sha256` 和两端 `run_sha256` 核对本轮套件及记录。逐端查看 `npy_files`、`npy_bytes`、`cases_with_extra_exports` 和 `cases`。每例的 `sample` 为报告原序号，`received` 是实际收到的数组阶段，`geometry` 单列，`missing_required` 只列当前范围的必需缺项。

各端 `stored_files` 和 `stored_bytes` 统计该端 NPY、`run.json` 和 `capture.json`。临时目录请选在原图目录外，必要时显式指定可写的 `TMPDIR`。`temporary_files` 与 `temporary_bytes` 统计经核验的 PNG 副本、快照、几何与回执，排除生产程序私有缓存和额外写入。以上均为逻辑字节。该文件供本地核账，普通 `inspect` 只核报告范围。额外材料不会扩大正式判定。

## 已接入程序怎样响应请求

新版适配器沿用 Live v2 回执。仅在本次 pair 明确选择输入时传递环境变量 `PIXELAUDIT_CAPTURE_SCOPE=input`。默认、完整模式、单端 capture 和 CI 清除该继承值。新版 Python 的 `job.input_only` 与 C++ 的 `job.input_only()` 可用于跳过纯诊断副本。原先调用的 `image` 和 `geometry` 在输入请求下也会自动省略写入。实际解码、裁剪、缩放、补边、归一化、模型推理和业务输出都要继续执行。在真正的消费点前调用 `job.tensor(...)`，保留送入模型的原始数组。拒绝未知或设备缓冲，不据地址猜测可读性。C++ 带步长 ROI 的可读容量从首个可见字节起算，见 [CPU 接口](V6-CPP.md)。

随包 `examples/capture55/record.py` 和 `record.cpp` 展示已有接线、负步长 NumPy 视图以及 C++ ROI。两者是无缩放教学程序，不能据此推断业务精度或源码排障耗时。
