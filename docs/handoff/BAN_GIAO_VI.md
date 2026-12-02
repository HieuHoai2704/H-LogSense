# H-logsen — Bàn giao

**Mã nguồn:** https://github.com/HieuHoai2704/H-LogSense
**Phiên bản:** 0.4.13 · **Ngày bàn giao:** 01/12/2026

Tệp này hướng dẫn cài và dùng H-logsen từ đầu đến cuối. Mỗi mục đánh số là một ý trọn vẹn, có thể dùng
làm một slide.

Cần hiểu sâu hơn từng trang và từng thuật toán thì đọc [hướng dẫn chi tiết](../HUONG_DAN_SU_DUNG_VI.md).

---

## Slide 1 — H-logsen là gì

Ứng dụng web tìm và điều tra **bất thường trong log hệ thống**.

**Vấn đề:** một hệ thống lớn sinh ra hàng triệu dòng log. Khi có sự cố, người trực không thể đọc hết.

**Cách giải:**

1. Đọc log vào cơ sở dữ liệu.
2. Chia thành **cửa sổ 5 phút cho mỗi máy chủ**.
3. Chấm điểm từng cửa sổ bằng 3 bộ phát hiện.
4. **Gộp các bất thường gần nhau thành sự cố**, kèm câu giải thích vì sao.
5. Người trực nhận việc, ghi chú, đánh dấu đã xử lý.

**Dữ liệu thử:** bộ BGL của Loghub — log siêu máy tính BlueGene/L, 4,7 triệu dòng, 215 ngày, **có nhãn
sẵn** nên đo được đúng sai.

---

## Slide 2 — Công nghệ

| Lớp | Công nghệ |
| --- | --- |
| Giao diện | Jinja2, CSS và JavaScript thuần (không framework) |
| Máy chủ | Flask, SQLAlchemy, Alembic |
| Cơ sở dữ liệu | MySQL 8.4 trong Docker, 26 bảng |
| Học máy | scikit-learn (hồi quy logistic, Isolation Forest) |
| Kiểm thử | unittest, Playwright |

**Quy mô:** 16.795 dòng Python · 12.263 dòng giao diện · 48 tệp kiểm thử · 14 ngôn ngữ.

---

## Slide 3 — Cần chuẩn bị gì

| | Yêu cầu |
| --- | --- |
| Hệ điều hành | macOS, Linux hoặc Windows |
| Python | 3.10 – 3.14 (khuyên 3.12) |
| Docker | Docker Desktop, phải đang chạy |
| Ổ đĩa | Khoảng 2 GB |
| Trình duyệt | Chrome, Edge, Firefox hoặc Safari |
| Mạng | Chỉ cần lúc tải mã nguồn và dữ liệu |

---

## Slide 4 — Cài đặt, bước 1/3: lấy mã nguồn

```bash
git clone https://github.com/HieuHoai2704/H-LogSense.git
```

```bash
cd H-LogSense
```

---

## Slide 5 — Cài đặt, bước 2/3: môi trường Python

Tạo môi trường riêng cho dự án:

```bash
python3.12 -m venv .venv
```

> Máy không có `python3.12`? Cài bằng `uv`:
> `uv python install 3.12 && "$(uv python find 3.12)" -m venv .venv`

Cài dự án cùng công cụ kiểm thử:

```bash
.venv/bin/python -m pip install -e ".[dev,qa]"
```

Trên Windows thay `.venv/bin/python` bằng `.venv\Scripts\python`.

> Mọi lệnh trong tệp này đều viết đủ đường dẫn `.venv/bin/python`, nên chạy được ngay mà không cần
> "kích hoạt môi trường". Nếu gõ `python` mà máy báo `command not found: python` thì đó là lý do:
> hãy dùng `.venv/bin/python`.

---

## Slide 6 — Cài đặt, bước 3/3: tải dữ liệu

Khoảng 57 MB, tải từ Zenodo:

```bash
curl -L -o data/raw/BGL.zip https://zenodo.org/api/records/8196385/files/BGL.zip/content
```

Kiểm tra tệp tải về:

```bash
shasum -a 256 data/raw/BGL.zip
```

Phải ra đúng chuỗi này, khác là tệp hỏng, tải lại:

```
d67fd82a711aea0157a9b83175892c6ee60e384a2ddf5bc51f39118453816da8
```

**Không bắt buộc**, nếu muốn thử chức năng "Phân tích thư mục": dựng 6 thư mục mẫu (tải thêm ~9 MB, tự
kiểm tra mã MD5 từng kho):

```bash
.venv/bin/python -m scripts.run.demo_folders
```

---

## Slide 7 — Chạy app

Bật Docker Desktop trước. Trên macOS, nếu Terminal báo không tìm thấy `docker`:

```bash
export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"
```

Chạy một lệnh duy nhất:

```bash
.venv/bin/python -m scripts.run.demo
```

Trình duyệt **tự mở** ở trang Tổng quan. Giữ cửa sổ Terminal này mở suốt buổi dùng.

**Tắt:** nhấn `Ctrl+C`, rồi `.venv/bin/python -m scripts.run.demo stop`.

---

## Slide 8 — Lần chạy đầu làm những gì

Khoảng **8 phút**, mỗi việc chỉ một lần. Các lần sau chỉ mất vài giây.

| Bước | Thời gian |
| --- | --- |
| Tạo MySQL trong Docker (cổng 127.0.0.1:3308) | ~1 phút |
| Tạo 26 bảng bằng Alembic | ~10 giây |
| Tạo 2 tài khoản, mật khẩu ngẫu nhiên | tức thì |
| Nạp 60.000 dòng BGL đầu tiên | ~1 phút |
| Chạy detector luật và Isolation Forest | ~1 phút |
| Huấn luyện mô hình Window LR | ~3,5 phút |
| Nạp 10 ngày dữ liệu kiểm tra (09/2005) | ~1 phút |
| Chấm điểm cả hai bộ bằng Window LR | ~1 phút |

Nếu lệnh bị ngắt giữa chừng, chạy lại là nó tiếp tục từ chỗ dở.

---

## Slide 9 — Đăng nhập

Hai tài khoản tạo sẵn, mật khẩu **ngẫu nhiên theo từng máy**:

| Tài khoản | Vai trò |
| --- | --- |
| `staff` | Nhân viên — toàn bộ phần phân tích |
| `admin` | Quản trị viên — thêm trang Quản lý người dùng |

Xem lại mật khẩu bất cứ lúc nào:

```bash
.venv/bin/python -m scripts.run.demo accounts
```

Lỡ đổi rồi quên, đặt lại mật khẩu mới:

```bash
.venv/bin/python -m scripts.run.demo reset-password staff
```

---

## Slide 10 — Bố cục màn hình

```
┌──────────────────────────────────────────────────────┐
│ H-logsen  [Phân tích] [Dự án] [Người dùng]  admin ▾ │
├───────────────┬──────────────────────────────────────┤
│ « GIÁM SÁT    │ Phân tích › Giám sát › Điều tra     │
│   Tổng quan   │ ┌──────────────────────────────────┐ │
│   Trình xem   │ │ Tên trang   [Dữ liệu] [Thời gian]│ │
│   Điều tra    │ ├──────────────────────────────────┤ │
│   Cảnh báo    │ │                                  │ │
│ VẬN HÀNH      │ │        nội dung trang            │ │
│   Chất lượng  │ │                                  │ │
│   Pipeline    │ └──────────────────────────────────┘ │
│   Lịch chạy   │                                      │
│ NGUỒN         │                                      │
│   Bộ dữ liệu  │                                      │
│   Loghub      │                                      │
└───────────────┴──────────────────────────────────────┘
```

Nút `«` thu gọn menu thành dải biểu tượng; app nhớ lựa chọn.

---

## Slide 11 — Mười một trang chức năng

| Trang | Dùng để |
| --- | --- |
| **Tổng quan** | Nhìn một lượt: có gì đáng lo không |
| **Trình xem log** | Đọc log thô, tìm kiếm có cú pháp, lọc nhanh |
| **Điều tra bất thường** | **Trang chính** — sự cố, biểu đồ, bằng chứng |
| **Cảnh báo** | Danh sách cảnh báo và luật cảnh báo |
| **Chất lượng dữ liệu** | Dữ liệu có đáng tin không |
| **Pipeline & job** | Đường đi dữ liệu và các job đã chạy |
| **Lịch chạy** | Hẹn giờ chạy lặp lại |
| **Bộ dữ liệu** | Phân tích thư mục log mới |
| **Danh mục Loghub** | 19 bộ dữ liệu công khai từ Zenodo |
| **Quản lý người dùng** | Duyệt tài khoản, cấp quyền từng bộ dữ liệu |
| **Dự án** | Workbench cho người phát triển (phần phụ) |

---

## Slide 12 — Trang Điều tra bất thường

Thứ tự từ trên xuống:

1. **Bộ lọc** — nguồn dữ liệu, khoảng thời gian, múi giờ, ô tìm kiếm.
2. **Bốn thẻ số** — sự cố, mức Cao, số máy ảnh hưởng, thời điểm đỉnh. Bấm được.
3. **Biểu đồ theo thời gian** — hình dạng là mức độ (◆ ▲ ● ○), vùng tô đánh số là sự cố.
4. **Cột bộ lọc** — trạng thái, mức ưu tiên, detector, máy chủ, kèm số đếm.
5. **Danh sách sự cố** — mở ra xem chi tiết.
6. **Bảng bất thường** — từng cái một, xuất CSV được.
7. **Khối Đánh giá** — so với nhãn gốc.

---

## Slide 13 — Mở một sự cố

![Một sự cố đang mở](../screenshots/guide/incident-window-lr.png)

| Thành phần | Nội dung |
| --- | --- |
| **Vì sao** | Câu giải thích bằng tiếng Việt, kèm số liệu thật |
| **Gộp vì** | Lý do các bất thường này đi chung |
| **Dòng log mẫu** | Lấy thẳng từ log gốc |
| **Ba nút** | Xem bất thường · Xem log · Mở bằng chứng |
| **Ô xử lý** | Trạng thái · Nhận xử lý · Ghi chú |

---

## Slide 14 — Ba bộ phát hiện

Cả ba làm việc trên cùng đơn vị: **cửa sổ 5 phút của một máy chủ**.

| Detector | Cách làm | Mạnh ở |
| --- | --- | --- |
| **Luật đếm** | Phân vị 99 của số sự kiện làm ngưỡng | Giải thích được 100%, không cần nhãn |
| **Isolation Forest** | 100 cây ngẫu nhiên, điểm nào dễ bị cô lập thì bất thường | Không cần nhãn |
| **Window LR** | Hồi quy logistic đọc cả nội dung chữ của log | Chính xác nhất |

Window LR huấn luyện **một lần** từ BGL, lưu thành tệp. App chỉ nạp khi mã SHA-256 khớp manifest.

---

## Slide 15 — Cách gộp sự cố

Hai bất thường vào chung một sự cố nếu **một trong ba điều** đúng:

1. **Trùng hoặc nối tiếp nhau về thời gian** — kể cả khác máy.
2. **Cùng máy chủ**, cách nhau không quá 10 phút.
3. **Cùng thành phần**, cách nhau không quá 10 phút.

Mỗi sự cố kéo dài **tối đa 60 phút**.

**Vì sao cần điều 1:** lúc đầu chỉ gộp theo cùng máy, 80 bất thường vẫn ra 71 sự cố. Thêm điều kiện trùng
thời gian thì còn 10 sự cố, vì sự cố BGL hay làm nhiều máy hỏng cùng lúc.

---

## Slide 16 — Kết quả: ba detector so với nhau

Trên bộ **BGL holdout 09/2005** — 37.821 cửa sổ, **ngoài** khoảng huấn luyện:

| Detector | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| **Window LR** | 99,77% | 99,83% | **0,998** |
| Luật đếm | 5,21% | 0,11% | 0,002 |
| Isolation Forest | 0% | 0% | 0,000 |

---

## Slide 17 — Nhưng con số đó đến từ đâu?

Ba mô hình **giống hệt nhau**, cùng dữ liệu, cùng ngưỡng, chỉ khác thứ được phép đọc:

| Mô hình | Được đọc | F1 (09/2005) |
| --- | --- | ---: |
| `base-lr` | 5 thống kê cửa sổ, **không có chữ** | 0,000 |
| `count-lr` | + mẫu log nào xuất hiện | 0,104 |
| `window-lr` | + **nội dung chữ** của mẫu | **0,998** |

**Kết luận:** gần như toàn bộ khả năng phát hiện đến từ nội dung chữ. Nhãn của BGL đi theo loại thông điệp,
nên mô hình đọc chữ học được chính quy tắc gắn nhãn.

Nghĩa là: mô hình **đúng** là tìm được cửa sổ có cảnh báo, nhưng **chưa chứng minh** bắt được sự cố mới có
thông điệp nó chưa từng thấy.

Câu này in thẳng trong app, không giấu trong tài liệu.

---

## Slide 18 — App tự cảnh báo khi số liệu không đáng tin

![Khối Đánh giá](../screenshots/guide/evaluation-panel.png)

Bộ **BGL demo** nằm trong khoảng huấn luyện, nên F1 = 1,0 trên đó là vô nghĩa. App hiện dòng:

> Bộ dữ liệu này nằm trong khoảng thời gian mô hình đã học. Precision và recall bên dưới là kết quả trên
> chính dữ liệu đã học, không phải đánh giá; hãy dùng bộ dữ liệu kiểm tra riêng.

Đổi sang bộ kiểm tra thì cảnh báo biến mất.

---

## Slide 19 — Kịch bản demo 10 phút

| Phần | Thời gian | Nội dung |
| --- | --- | --- |
| **A** | 1 phút | Tổng quan: 60.000 dòng, 2.390 bất thường, 16 sự cố |
| **B** | 4 phút | Điều tra: biểu đồ, mở sự cố, đọc "Vì sao", bấm Xem log, lọc |
| **C** | 3 phút | Mở khối Đánh giá: chất lượng gộp, bảng detector, **bảng bỏ nội dung** |
| **D** | 1 phút | Đổi sang bộ kiểm tra 09/2005: cảnh báo biến mất, số liệu thật |
| **E** | 1 phút | Phân tích thư mục `data/demo/HDFS-hadoop` ngay tại chỗ (5 giây) |

Phần E cần thư mục mẫu. Dựng một lần bằng `python -m scripts.run.demo_folders` (tải ~9 MB).

> Khi demo tránh thư mục `Apache-web-server`: log trải 264 ngày nên ra 101 sự cố rời rạc, nhìn rối.

---

## Slide 20 — Kiểm thử

| Loại | Số lượng | Kết quả |
| --- | ---: | --- |
| Kiểm thử đơn vị | 475 | Đạt |
| Kiểm thử trên MySQL thật | 158 | Đạt |
| QA trình duyệt — Điều tra | 22 | Đạt |
| QA trình duyệt — workbench | 24 | Đạt |
| Lint và kiểm tra kiểu | 323 tệp | Đạt |

Chạy đủ bộ:

```bash
.venv/bin/ruff check . && .venv/bin/mypy --platform linux && .venv/bin/python -B -m unittest discover -s tests
```

---

## Slide 21 — Bảo mật

| Nguyên tắc | Cách làm |
| --- | --- |
| **Từ chối mặc định** | Không đăng nhập thì chỉ trang công khai trả lời |
| **Phân quyền theo bộ dữ liệu** | Mỗi người chỉ thấy bộ đã được cấp |
| **Trang trước đăng nhập không lộ gì** | Có bài kiểm thử khẳng định điều này |
| **CSRF** | Mọi yêu cầu thay đổi dữ liệu phải kèm token |
| **Quyền MySQL tối thiểu** | App chỉ có `SELECT, INSERT, UPDATE`; `DELETE` cho 4 bảng |
| **Không tin tệp ngoài** | Mô hình chỉ nạp khi SHA-256 khớp manifest |

---

## Slide 22 — Giới hạn đã biết

1. Chỉ BGL có nhãn; 5 thư mục demo còn lại không đo được chất lượng.
2. Mô hình học nội dung thông điệp, chưa chứng minh bắt được lỗi với thông điệp lạ.
3. Window LR gắn với từ vựng BGL, chưa dùng được cho bộ dữ liệu khác.
4. Không xử lý log thời gian thực.
5. Cách gộp sự cố là heuristic, đã đo nhưng chưa tối ưu tham số.
6. Email chỉ ghi ra tệp, trừ khi cấu hình SMTP thật.
7. Chưa thử nhiều người dùng đồng thời.
8. Giai đoạn 10/2005–01/2006: tỷ lệ báo nhầm 1,12% vượt mục tiêu 0,2% — **NO-GO** cho cảnh báo thật.

---

## Slide 23 — Khi gặp lỗi

| Hiện tượng | Cách sửa |
| --- | --- |
| `command not found: python` | Dùng `.venv/bin/python` thay cho `python` |
| `docker: command not found` | `export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"` |
| "Tài khoản cần cơ sở dữ liệu MySQL" | Bật Docker Desktop rồi chạy lại lệnh demo |
| Sai mật khẩu | `python -m scripts.run.demo reset-password staff` |
| Job nằm mãi ở "Đang chờ" | Worker chưa chạy — dùng lệnh demo, nó tự bật |
| Nút "Xếp job Window LR" báo lỗi | `python -m scripts.ml.train_window_model` |
| Bộ dữ liệu trống | Thiếu `data/raw/BGL.zip` — xem slide 6 |
| Trang Điều tra không có sự cố | Bấm "Xóa bộ lọc" |

**Nhật ký:** `.local/demo/worker.log` · `.local/demo/ingestion.log` · `~/.h-logsen/outbox`

---

## Slide 24 — Tài liệu kèm theo

| Tệp | Nội dung |
| --- | --- |
| `README.md` | Giới thiệu và mô tả từng tính năng |
| `docs/HUONG_DAN_SU_DUNG_VI.md` | Hướng dẫn chi tiết 14 mục |
| `docs/development/RUN_DEMO_VI.md` | Hướng dẫn chạy ngắn gọn |
| `docs/ml/BGL_WINDOW_BASELINE_RESULTS_VI.md` | Kết quả nghiên cứu trên toàn bộ BGL |
| `docs/database/ARCHITECTURE.md` | Kiến trúc cơ sở dữ liệu |
| `docs/database/API.md` | Mô tả API |

**Mã nguồn:** https://github.com/HieuHoai2704/H-LogSense

**Dữ liệu:** Loghub (Zhu và cộng sự, ISSRE 2023) — Zenodo 8196385, giấy phép trong
`data/raw/LOGHUB_LICENSE.txt`.
