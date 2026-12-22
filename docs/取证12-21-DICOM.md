# 04 · DICOM 控制台原件对测（12 月 21–22 日）

## D0 身份和调用边界

离线包 data/resources/officebox/dicomconverter，appinfo.json 版本 3.0.0。以下为本轮本地证据 ID。

|文件|版本来源|SHA-256|
|---|---|---|
|dicomconverter.exe|FileVersion 1.2.0.0|A076789B0C6A8CDA578CF94E8893E76E089E4A26EC53EE3971087A3F0B0DC798|
|dcm.dll|FileVersion 空，运行自报 DCM2JPG vers 11/02 by Chris Rorden|806C1CCAB72445B317CCA951C9635141D208BF8F1FF17C15CD53D68E86C4E650|

历史 GUI 导出 → [子进程实录](DICOM原版输出核验-2026-12-05.md) → dcm.dll -f p -o 输出目录 -z 1 输入。本轮先核对原件，再直接启动同哈希的控制台 EXE 副本 → 每次单独传入一个文件 → BMP → Pillow 解码。没有重新跑 GUI。D0 帮助来自 --help 被当作缺失文件后打印的用法，列出 -b/-c 为自动 a、头信息 h 或手填窗位 -9999…9999、窗宽 0…9999，未列帧选项。以下只用 -s y -f b 输入绝对路径，默认头窗口。

[下载 D1–D6 的合成 DCM、原版 BMP、SHA-256 清单及生成脚本](assets/dcm1221.zip)。文件主名对应下表，未附原程序。脚本限空白测试目录，probe.py 在最后的 rle 超时，随后单独执行 more.py。样本是显式小端、16×16 的标签探针，未做完整临床 IOD 合规验证。

## 原版实测

灰阶输入为无符号 16 位，0…7 连续重复，默认 MONOCHROME2，窗位 4、宽 8，斜率 2、截距 −2。记录首行前八值。

|ID / 主名|单项变化|原版结果|
|---|---|---|
|D1 slope|基准|0 0 0 63 127 191 255 255|
|D1 noslope / noint|斜率改 1 / 截距改 0|0 0 0 31 63 95 127 159 / 0 63 127 191 255 255 255 255|
|D1 frac|斜率 1.5|0 0 0 0 63 127 191 255|
|D2 inverse / pad / overlay|分别换 MONOCHROME1、填充值 7、6000 组全开独立覆盖层|三份均与 slope 文件逐字节相同|
|D2 auto / autopad|去窗口，后者另设填充值 7|均为 0 0 42 85 127 170 212 255，文件相同|
|D3 voi / modality|各加一张 8 项 16 位逆序 LUT，值 7…0|均与 slope 文件相同|
|D3 onlyvoi / onlymod|voi 去窗口 / modality 去斜率截距|前者同 auto 首八值，后者 0 31 63 95 127 159 191 223|
|D4 rgb / planar|8 位红绿蓝白循环，交错与分平面|两份 RGB BMP 相同，红绿蓝白准确|
|D4 ybr|同交错字节声明 YBR_FULL|RGB 依次 (76,255,28)、(0,48,225)、(178,0,0)、(255,120,255)|
|D4 palette / enhanced|8 位索引 0…7，三通道各 8 项 16 位，红绿蓝循环，置于顶层 / Enhanced Palette Color LUT Sequence 单项内|顶层索引 0 为 (19,19,19)，随后绿蓝红循环，亮通道 255、其余 19。序列版为灰色 0 55 92 128 164 201 237 255|
|D5 multi / many|正序、逆序、常量 4 三帧 / 十二帧重复|multi1.bmp 到 multi3.bmp 按存储顺序输出，首帧同 slope，次帧首八值逆序，末帧全 127。many01.bmp 到 many12.bmp 补零|
|D6 rle|同基准经 pydicom RLE Lossless 封装|静默模式 5 秒未返回，由测试器终止，未取得 BMP。其余首轮样本退出码 0|

## 静态观察和推断

D0 的 objdump -p 导入表列 Windows 系统库及 LoadLibraryA、LoadLibraryExA、GetProcAddress。未据此确定压缩解码器，动态加载、静态链接和错误对话框阻塞均待查。D6 不能判定 RLE 不支持，JPEG-LS、JPEG 2000 等仍未核。

D1 整数样本与先按斜率截距变换再按窗映射相容，也可能先换算原始像素域窗界。frac 在输入 4 输出 63，直接浮点映射 (4×1.5−2)×255/8 会得到 127.5，不能直接套用。D2、D3 未出现可见反转、填充值排除、覆盖层绘制或逆序 LUT 效果，无法给这些阶段排执行顺序。D4 仅说明该增强序列探针没有恢复颜色，缺完整增强对象、补充调色板和分段 LUT 对照。D5 未测带时间或空间排序标签的增强帧，不能外推帧选择及跨文件排序。内部函数地址和实际压缩组件版本仍待动态追踪。

## D7 压缩失败复核（12 月 22 日）

用相同 F006 和参数重跑 D6。2 秒时按本次 PID 枚举到 TMessageForm（标题 dcm）和 OK 按钮，PrintWindow 得到 [RLE 弹窗](evidence-1221/rle.png)。[模块快照](evidence-1221/rle.log)中未识别出独立的第三方解码 DLL。另用 [j2k.py](evidence-1221/j2k.py) 将同一探针改成 16×16、8 位无符号、单帧 JPEG 2000 Lossless，封装前以 Pillow 解码核对字节。该[输入](evidence-1221/j2k.dcm)也显示 [Error reading image.](evidence-1221/j2k.png)，见[快照](evidence-1221/j2k.log)。两次均在弹窗时终止，仅对各自测试进程操作，未取到 BMP。故静默开关在这两例不能保证无人值守。无法区分封装、标签检查和具体解码失败，亦不能用一次模块快照排除内置或短暂加载的解码器。

## D8–D10 窗参数与帧顺序复核（12 月 22 日）

[第二组输入、原版输出、日志、SHA-256 与复验脚本](assets/dcm1222.zip)。复核 D0 同哈希控制台副本，入口和参数沿用 D0。以 slope.dcm 为模板，改为每行 0…15，16 行重复。82 次独立调用得到 84 张 BMP。复现顺序为 follow.py → test.py → verify.py，需另备原件。test.txt 中 predict 是探索时的候选式，最终核对以 verify.py 为准。

### D8 实测与拟合

- s0…s8 只换斜率，窗位和窗宽均为 8，截距为 0。斜率 0.5、1、1.5、1.75、2 在输入 6 处分别输出 0、63、191、191、255。
- c0…c6 窗位 7.5、8、8.49、8.5、8.51、9、9.5 对应灰度 127 的输入依次是 8、8、8、8、9、9、10。w0…w6 窗宽 7、7.5、8、8.5、9、9.5、10 对应有效半宽 3、4、4、4、4、5、5。
- b0…b7 固定斜率 1.5、窗位 4、窗宽 8，截距 −2、−1.5、−1、0、0.5、1、1.5、2 的中点依次是 5、4、4、3、2、2、1、1。t0…t44 为种子 77 的交叉参数探针。t2 窗位 7.5、斜率 2、截距 0.5，中点为 4，若延迟到最后才舍入会得到 3。

**黑箱拟合，未确认内部指令顺序。** 对有顶层窗的 79 张单帧 BMP，以下计算在 20,224 个像素上全部一致。R 表示最近整数，恰半取偶。C、W、S、B 分别为窗位、窗宽、斜率、截距，x 为原始无符号像素。

~~~text
m = R(R(C) / S − B)
h = floor(R(W) / S / 2)
gain = float32(255 / (2h))
y = trunc(clip((x − m + h) × gain, 0, 255))
~~~

乘法使用扩展为双精度的 gain。直接用双精度计算增益，t10、t20、t28、t29 各有最大 1 级偏差。回看 D1 frac，m=5、h=2，输入 4 得 63。样本仅覆盖正斜率、非零有效半宽及无符号数据，不能确定负向截断、零宽、手填覆盖及极端值行为。

### D9 反转实测

s2、inverse、presentation、both 分别为基准、MONOCHROME1、PresentationLUTShape=INVERSE、两者同时开启，四个 BMP 字节相同。移除窗口后 auto 和 autoinv 也逐字节一致，首行末两值均为 254、255。该路径未见反转，其他 IOD 及实际 Presentation State 文件仍待验证。

### D10 帧标签实测

frames.dcm 设三帧时间增量 0、100、200，逐帧 InStackPositionNumber 和 TemporalPositionIndex 都为 3、2、1，逐帧窗位 6、4、2，宽 4，顶层窗位 8、宽 8。frames1.bmp 首行同 s2、frames2.bmp 为逆序、frames3.bmp 输入恒为 7 输出恒为 95，均符合存储顺序和顶层窗口。该标签探针没有按递减编号重排或套逐帧窗口，仍不能代替完整增强 CT/MR、多实例或无顶层窗口的试验。
