# H-logsen: hướng dẫn sử dụng và giải thích chi tiết

Tài liệu này dành cho người dùng và người chấm. Nó trả lời ba câu hỏi: **chạy app thế nào**, **mỗi trang
dùng để làm gì**, và **bên dưới nó hoạt động ra sao**.

Nếu bạn chỉ cần chạy nhanh để xem, đọc [mục 2](#2-chạy-app) rồi nhảy tới [mục 11](#11-kịch-bản-demo-10-phút).

---

## Mục lục

1. [H-logsen là gì](#1-h-logsen-là-gì)
2. [Chạy app](#2-chạy-app)
3. [Tài khoản và đăng nhập](#3-tài-khoản-và-đăng-nhập)
4. [Bố cục chung](#4-bố-cục-chung)
5. [Từng trang một](#5-từng-trang-một)
6. [Ba bộ phát hiện](#6-ba-bộ-phát-hiện-detector)
7. [Gộp bất thường thành sự cố](#7-gộp-bất-thường-thành-sự-cố)
8. [Xử lý sự cố](#8-xử-lý-sự-cố)
9. [Đánh giá và thí nghiệm bỏ nội dung](#9-đánh-giá-và-thí-nghiệm-bỏ-nội-dung)
10. [Bên trong: kiến trúc kỹ thuật](#10-bên-trong-kiến-trúc-kỹ-thuật)
11. [Kịch bản demo 10 phút](#11-kịch-bản-demo-10-phút)
12. [Vòng kiểm tra](#12-vòng-kiểm-tra)
13. [Giới hạn đã biết](#13-giới-hạn-đã-biết)
14. [Xử lý sự cố khi chạy](#14-xử-lý-sự-cố-khi-chạy)

---

## 1. H-logsen là gì

H-logsen là một **ứng dụng web** giúp tìm và điều tra bất thường trong log hệ thống.

Vấn đề nó giải: một hệ thống lớn sinh ra hàng triệu dòng log. Khi có sự cố, người trực không thể đọc hết.
H-logsen đọc log, chấm điểm từng **cửa sổ 5 phút của mỗi máy chủ**, đánh dấu những cửa sổ bất thường, rồi
**gộp các bất thường gần nhau thành sự cố** kèm một câu giải thích vì sao.

**Dữ liệu dùng để thử.** Bộ BGL của Loghub: log của siêu máy tính BlueGene/L tại Lawrence Livermore
(4,7 triệu dòng, 215 ngày). Mỗi dòng log có sẵn nhãn do quản trị viên ghi lúc đó, nên **đo được** mô hình
đúng hay sai. Giấy phép ở `data/raw/LOGHUB_LICENSE.txt`.

**Công nghệ:** Flask, Jinja2, SQLAlchemy, MySQL 8.4, Alembic, scikit-learn, Playwright (chỉ để kiểm thử).
Khoảng 16.000 dòng Python và 12.000 dòng giao diện, 48 tệp kiểm thử.

---

## 2. Chạy app

### 2.1 Cần có

| | |
| --- | --- |
| Python | 3.10 – 3.14 (khuyên 3.12) |
| Docker | Docker Desktop đang chạy |
| Dữ liệu | `data/raw/BGL.zip` (57 MB, tải từ Zenodo, xem bên dưới) |
| Trình duyệt | Chrome, Edge, Firefox hoặc Safari |

### 2.2 Cài lần đầu

```bash
python3.12 -m venv .venv
```

```bash
.venv/bin/python -m pip install -e ".[dev,qa]"
```

> Tài liệu này luôn viết đủ đường dẫn `.venv/bin/python`, nên lệnh chạy được ngay mà không cần "kích hoạt
> môi trường". Nếu gõ `python` mà máy báo `command not found: python` thì đó chính là lý do. Trên Windows
> thay `.venv/bin/python` bằng `.venv\Scripts\python`.

```bash
curl -L -o data/raw/BGL.zip https://zenodo.org/api/records/8196385/files/BGL.zip/content
```

Kiểm tra tệp tải về (phải ra đúng chuỗi này, nếu khác là tệp hỏng):

```bash
shasum -a 256 data/raw/BGL.zip
```

> `d67fd82a711aea0157a9b83175892c6ee60e384a2ddf5bc51f39118453816da8`

### 2.3 Mỗi lần chạy

Trên macOS, nếu Terminal không tìm thấy lệnh `docker`:

```bash
export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"
```

Bật Docker Desktop rồi chạy:

```bash
.venv/bin/python -m scripts.run.demo
```

Trình duyệt tự mở ở trang **Tổng quan**. Giữ cửa sổ Terminal này mở suốt buổi dùng; `Ctrl+C` để tắt.

**Lần chạy đầu mất khoảng 8 phút** và làm những việc sau, mỗi việc chỉ một lần (đo trên MacBook Air M-series):

| Bước | Thời gian | Nội dung |
| --- | --- | --- |
| Tạo MySQL | ~1 phút | Container `hlogsen-demo-mysql`, cổng 127.0.0.1:3308, mật khẩu ngẫu nhiên |
| Tạo bảng | ~10 giây | Chạy 11 migration Alembic |
| Tạo tài khoản | tức thì | `admin` và `staff`, mật khẩu ngẫu nhiên |
| Nạp BGL | ~1 phút | 60.000 dòng đầu (03–05/06/2005) vào bộ dữ liệu **BGL demo** |
| Chạy detector luật và Isolation Forest | ~1 phút | Qua đúng API và worker như thật |
| Huấn luyện mô hình Window LR | ~3,5 phút | Từ `BGL.zip`, lưu vào `.local/model_artifacts/window-lr/` |
| Nạp dữ liệu kiểm tra | ~1 phút | 10 ngày của 09/2005 (56.060 dòng) vào bộ **BGL holdout 09/2005** |
| Chấm điểm Window LR cho cả hai bộ | ~1 phút | 53.139 và 37.821 cửa sổ |

Các lần sau chỉ bật container và mở app, mất vài giây. Nếu lệnh bị ngắt giữa chừng, chạy lại là nó tiếp
tục từ chỗ dở, không làm lại từ đầu.

### 2.4 Tắt

`Ctrl+C` ở cửa sổ Terminal, rồi tắt MySQL (dữ liệu vẫn giữ):

```bash
.venv/bin/python -m scripts.run.demo stop
```

### 2.5 Chạy bằng tay (không dùng lệnh demo)

Lệnh demo đã bật sẵn hai worker nền. Nếu tự chạy app bằng `python -m app.workbench` thì phải tự mở worker,
nếu không các job sẽ nằm chờ mãi:

```bash
export DATABASE_URL="$(.venv/bin/python -c "import json; from app.workbench.local_database import demo_url; print(demo_url(json.load(open('.local/demo/demo.json'))))")"
```

```bash
.venv/bin/python -m scripts.run.worker
```

---

## 3. Tài khoản và đăng nhập

App tạo sẵn hai tài khoản, mật khẩu ngẫu nhiên theo từng máy:

| Tài khoản | Vai trò | Dùng được |
| --- | --- | --- |
| `staff` | Nhân viên | Toàn bộ phần phân tích |
| `admin` | Quản trị viên | Như trên, thêm trang Quản lý người dùng |

Xem lại mật khẩu:

```bash
.venv/bin/python -m scripts.run.demo accounts
```

Mật khẩu cũng nằm trong `.local/demo/accounts.txt` (chỉ chủ máy đọc được, không có trong Git).

**Nếu đã đổi mật khẩu trong app rồi quên**, đặt lại bằng:

```bash
.venv/bin/python -m scripts.run.demo reset-password staff
```

Lệnh này sinh mật khẩu mới, in ra màn hình, ghi vào `accounts.txt`, và kết thúc mọi phiên đăng nhập cũ của
tài khoản đó. Đổi `staff` thành `admin` cho tài khoản kia.

**Cách khác, không cần Terminal:** ở trang đăng nhập bấm **Quên mật khẩu?**, nhập
`staff@demo.h-logsen.local`. App không gửi email thật mà ghi ra tệp; mở thư mục `~/.h-logsen/outbox`, mở
tệp `.eml` mới nhất và bấm link trong đó. Link dùng được 60 phút và chỉ khi app đang chạy.

**Đăng ký mới:** trang đăng nhập có liên kết **Đăng ký**. Tài khoản mới là tài khoản nhân viên và phải chờ
quản trị viên duyệt ở trang Quản lý người dùng.

**Về bảo mật của các trang trước khi đăng nhập.** Trang đăng nhập, đăng ký và quên mật khẩu **không hiện
bất cứ thứ gì lấy từ cơ sở dữ liệu**: không tên bộ dữ liệu, không tên máy chủ, không dòng log, không con số.
Có một bài kiểm thử chạy trên MySQL thật khẳng định điều này, để sau này không ai vô tình thêm vào.

---

## 4. Bố cục chung

```
┌─────────────────────────────────────────────────────────────┐
│ H-logsen   [Phân tích] [Dự án] [Người dùng]    admin · Thoát│  ← thanh trên
├──────────────┬──────────────────────────────────────────────┤
│ «            │ Phân tích › Giám sát › Điều tra bất thường   │  ← đường dẫn vị trí
│ GIÁM SÁT     │ ┌──────────────────────────────────────────┐ │
│  Tổng quan   │ │ Tên trang        [Bộ dữ liệu] [Thời gian]│ │  ← hàng tiêu đề
│  Trình xem…  │ ├──────────────────────────────────────────┤ │
│  Điều tra    │ │                                          │ │
│  Cảnh báo    │ │              nội dung trang              │ │
│ VẬN HÀNH     │ │                                          │ │
│  Chất lượng  │ └──────────────────────────────────────────┘ │
│  Pipeline    │                                              │
│  Lịch chạy   │                                              │
│ NGUỒN        │                                              │
│  Bộ dữ liệu  │                                              │
│  Loghub      │                                              │
└──────────────┴──────────────────────────────────────────────┘
```

**Những quy ước dùng chung ở mọi trang:**

- **Nút `«` ở đầu menu** thu menu còn một dải biểu tượng rộng 52px; bấm `»` để mở lại. App nhớ lựa chọn,
  chuyển trang vẫn giữ nguyên.
- **Đường dẫn vị trí** ở đầu mỗi trang cho biết bạn đang ở đâu.
- **Tiêu đề kèm số trong ngoặc**, ví dụ "Sự cố (10)".
- **Liên kết "Giải thích"** cạnh tiêu đề: bấm mới hiện lời giải thích, để màn hình không bị chữ phủ kín.
- **Chữ monospace** chỉ dùng cho dữ liệu log: giờ, tên máy, nội dung dòng log.
- **Mức độ nghiêm trọng thể hiện bằng hình dạng**, không chỉ bằng màu: ◆ Nghiêm trọng, ▲ Cao, ● Trung bình,
  ○ Thấp. Người bị mù màu vẫn phân biệt được.
- **Ngôn ngữ:** ô chọn ở góc phải trang đăng nhập, 14 thứ tiếng. Số theo đúng kiểu từng tiếng
  (tiếng Việt: `13.576`; tiếng Anh: `13,576`).

---

## 5. Từng trang một

### 5.1 Tổng quan — `/analysis/overview`

Trang mở đầu sau khi đăng nhập. Trả lời câu "hệ thống có gì đáng lo không?"

- **Hàng thẻ số:** số sự kiện đã phân tích, số sự kiện nghiêm trọng, số bất thường kèm số sự cố, số cảnh báo
  đang mở, điểm chất lượng dữ liệu. Mỗi thẻ bấm được, dẫn thẳng tới danh sách tương ứng.
- **Cần chú ý:** những việc đáng xem trước, xếp theo mức độ.
- **Khối lượng log 48 giờ:** cột theo giờ, phần sự kiện nghiêm trọng tô đậm.
- **Luồng dữ liệu:** 5 bước từ log thô tới cảnh báo, kèm trạng thái.

Thẻ "Bất thường" ghi thêm *"10 sự cố, 10 cần xử lý"*, lấy đúng con số mà trang Điều tra tính, nên hai trang
không bao giờ nói khác nhau.

### 5.2 Trình xem log — `/?workspace=logs`

Nơi đọc log thô, như `grep` nhưng có bộ lọc và biểu đồ.

**Cú pháp tìm kiếm** (gõ vào ô trên cùng):

| Cú pháp | Ý nghĩa |
| --- | --- |
| `level:ERROR` | Lọc theo mức log |
| `host:R02-M1*` | Lọc theo máy; `*` ở cuối là khớp tiền tố |
| `service:KERNEL` | Lọc theo thành phần |
| `-level:INFO` | Dấu trừ để loại trừ |
| `"machine check"` | Cụm chính xác trong nội dung |
| `timeout -retry` | Nhiều từ: phải có đủ; `-từ` loại trừ |

Ví dụ đầy đủ: `host:R02-M1* level:ERROR -service:KERNEL "machine check"`

**Các phần trên trang:**

- **Dải "Lỗi tăng đột biến":** tự phát hiện các đoạn có nhiều lỗi bất thường. Bấm vào cả dòng để phóng to
  đúng đoạn đó.
- **Số lượng log:** biểu đồ cột theo thời gian; kéo chuột để chọn khoảng.
- **Bộ lọc nhanh** (cột trái): bấm để lọc, giữ Shift và bấm để loại trừ.
- **Tab Log / Mẫu log:** "Mẫu log" gom các dòng giống nhau thành mẫu, ví dụ `generating core.<*>`.
- **Bộ lọc đã lưu:** lưu một truy vấn hay dùng, lần sau chọn lại.
- **Trực tiếp:** tự làm mới mỗi 15 giây.
- **Xuất CSV theo bộ lọc:** tải về đúng những dòng đang lọc.

Cuối trang có ba khối mở rộng: **Bộ dữ liệu**, **Nhập log**, **Cảnh báo**.

### 5.3 Điều tra bất thường — `/?source=db-1`

**Đây là trang chính của đề tài.**

Thứ tự từ trên xuống:

1. **Bộ lọc:** nguồn dữ liệu, phạm vi thời gian, múi giờ, ô tìm kiếm.
2. **Bốn thẻ số:** sự cố, mức Cao/Nghiêm trọng, số máy bị ảnh hưởng, thời điểm đỉnh. Cả bốn bấm được.
3. **Biểu đồ bất thường theo thời gian:**
   - Mỗi điểm là một khoảng thời gian; hình dạng cho biết mức độ.
   - Vùng tô đánh số `#1`, `#2`… là các sự cố.
   - Tick **Hiện lượng log** để so sánh với tổng lượng log (đường nét đứt).
   - Kéo chuột ngang biểu đồ để chọn một khoảng; dùng phím mũi tên cũng được.
4. **Cột bộ lọc bên trái:** trạng thái, mức ưu tiên, detector, máy chủ, thành phần, mỗi mục kèm số đếm.
   Tick là lọc ngay. Dưới 1024px cột này gập lại thành nút **Bộ lọc**.
5. **Danh sách sự cố.** Bấm một sự cố để mở chi tiết:
   - **Vì sao:** câu giải thích bằng tiếng Việt. Câu này khác nhau theo detector:
     - Luật đếm: *"R17 ghi 46 sự kiện trong 5 phút; ngưỡng là 1."*
     - Isolation Forest: *"R17: điểm Isolation Forest −0,25 thấp hơn ngưỡng −0,10 (46 sự kiện)."*
     - Window LR: *"R22-M0-N6-C:J15-U01: mô hình Window LR cho 100% (điểm 10,01, ngưỡng 3,50) với 38 sự
       kiện trong cửa sổ. Mẫu log nổi bật nhất: "rts panic! - stopping execution" ×1."*
   - **Gộp theo:** lý do các bất thường này được gộp chung, kèm detector và máy chủ liên quan.
   - **Dòng log mẫu** lấy thẳng từ log gốc.
   - **Ba nút:** Xem bất thường, Xem log, Mở bằng chứng.
   - **Ô xử lý:** trạng thái, nhận việc, ghi chú (xem [mục 8](#8-xử-lý-sự-cố)).
6. **Bảng bất thường:** từng bất thường một, phân trang, xuất CSV được.
7. **Ba khối thu gọn ở cuối:** chi tiết theo detector, độ phủ dữ liệu,
   **Đánh giá so với nhãn gốc** (xem [mục 9](#9-đánh-giá-và-thí-nghiệm-bỏ-nội-dung)).

![Một sự cố đang mở: câu "Vì sao" của Window LR, lý do gộp, dòng log mẫu và ô xử lý sự cố](screenshots/guide/incident-window-lr.png)

### 5.4 Cảnh báo

Nằm trong khối **Cảnh báo** ở cuối Trình xem log. Gồm danh sách cảnh báo đã sinh, nút chạy detector, và
form tạo luật cảnh báo (chọn mức ưu tiên tối thiểu, máy chủ, thời gian nghỉ giữa hai cảnh báo).

Luật cảnh báo chạy khi có job detector hoàn tất. Email ghi ra `~/.h-logsen/outbox` trừ khi đặt `SMTP_ENABLED=1`.

### 5.5 Chất lượng dữ liệu — `/analysis/quality`

Kiểm tra bản thân dữ liệu có đáng tin không, trước khi tin vào kết quả phát hiện.

- **Điểm 0–100** và 5 phép kiểm tra: dòng sai định dạng, dòng trùng lặp, thiếu trường, khoảng trống thời
  gian, số dòng tụt.
- **Lưới độ phủ theo giờ:** mỗi ô là một giờ, càng đậm càng nhiều sự kiện. Giờ **không có sự kiện nào** mà
  lại nằm giữa khoảng dữ liệu thì được **viền vàng** (không tô đỏ, vì đỏ ở chỗ khác nghĩa là lỗi).

### 5.6 Pipeline & job — `/analysis/pipeline`

Đường đi của dữ liệu từ tệp thô tới cảnh báo, và danh sách các job đã chạy: loại job, trạng thái, số dòng
đã xử lý, mã lỗi nếu có. Bấm một job để xem chi tiết, hoặc chạy lại job lỗi.

### 5.7 Lịch chạy — `/analysis/schedules`

Hẹn giờ chạy lặp lại, ví dụ "detector luật mỗi 60 phút" hoặc "nạp thêm 10.000 dòng mỗi 15 phút".
Khoảng cách cho phép là 5 phút đến 7 ngày. Worker nền sẽ tự xếp job khi đến giờ.

### 5.8 Bộ dữ liệu — `/manage/datasets`

- **Phân tích thư mục dữ liệu:** chọn một thư mục log, app tự nhận dạng định dạng (10 định dạng Loghub:
  BGL, HDFS, Thunderbird, Spark, Zookeeper, Hadoop, OpenStack, Apache, HPC, Windows), tạo bộ dữ liệu, nhập
  từng tệp, chạy detector, rồi hiện nút mở trang Điều tra.

  Thư mục mẫu nằm trong `data/demo/`. Đây là dữ liệu nghiên cứu nên không nằm trong Git; dựng một lần
  bằng lệnh dưới đây (tải khoảng 9 MB còn thiếu, kiểm tra mã MD5 của từng kho):

  ```bash
  .venv/bin/python -m scripts.run.demo_folders
  ```

  Sáu thư mục dựng được:

  | Thư mục | Nội dung | Thời gian |
  | --- | --- | --- |
  | `HDFS-hadoop` | 2.000 dòng mẫu HDFS | ~5 giây |
  | `OpenStack-cloud` | 18.434 dòng, lỗi máy ảo được cố ý gây ra | ~8 giây |
  | `Apache-web-server` | 56.482 dòng trong 264 ngày | ~16 giây |
  | `Hadoop-network-disconnection` | ~100.000 dòng, có stack trace Java | ~16 giây |
  | `Zookeeper` | 74.380 dòng trong 27 ngày | ~18 giây |
  | `BGL-supercomputer` | 100.000 dòng BGL (sau phần demo) | ~1 phút |

- **Danh sách bộ dữ liệu:** đổi tên, xem log, xóa (chỉ khi rỗng).
- **Tạo bộ dữ liệu** thủ công.

### 5.9 Danh mục Loghub — `/manage/datasets/catalog`

Đọc thẳng từ Zenodo API, liệt kê 19 bộ dữ liệu Loghub kèm dung lượng, mã MD5 và cho biết tệp nào đã có
trong `data/raw/`. Cần mạng.

### 5.10 Quản lý người dùng — `/account/admin/users` (chỉ `admin`)

Duyệt tài khoản chờ, thêm, sửa, xóa, cấp quyền truy cập từng bộ dữ liệu.

**Phân quyền hoạt động theo nguyên tắc từ chối mặc định:** một người chỉ thấy bộ dữ liệu đã được cấp. Mọi
truy vấn đều lọc theo danh sách đó, kể cả API.

### 5.11 Dự án

Tab thứ hai trên thanh trên: mở một thư mục trên máy, xem tệp, chạy lệnh trong terminal, phân tích tệp
`.csv`, `.jsonl`, `.parquet`. Đây là phần phụ trợ cho người phát triển, **không thuộc phần demo chính**.

---

## 6. Ba bộ phát hiện (detector)

Cả ba đều làm việc trên cùng một đơn vị: **cửa sổ 5 phút của một máy chủ**. Ví dụ, "máy R17 trong khoảng
15:50–15:55" là một cửa sổ. Mỗi cửa sổ được mô tả bằng 5 con số:

| Đặc trưng | Ý nghĩa |
| --- | --- |
| `log1p_event_count` | Số sự kiện (đã lấy log) |
| `high_severity_fraction` | Tỷ lệ dòng ERROR/FATAL/SEVERE/FAILURE |
| `distinct_template_fraction` | Số mẫu log khác nhau chia cho số dòng |
| `dominant_template_fraction` | Tỷ lệ của mẫu log xuất hiện nhiều nhất |
| `log1p_mean_message_length` | Độ dài trung bình của dòng log |

### 6.1 Detector luật (`host-window-rule`)

**Cách làm:** lấy phân vị 99 của số sự kiện trong nửa đầu dữ liệu làm ngưỡng. Cửa sổ nào vượt ngưỡng thì
bị đánh dấu.

**Vì sao vẫn giữ:** đây là mốc so sánh. Một mô hình học máy phải thắng được cách làm đơn giản này thì mới
đáng dùng. Ưu điểm của nó là dễ giải thích hoàn toàn: *"R17 ghi 46 sự kiện trong 5 phút; ngưỡng là 1"*.

### 6.2 Isolation Forest (`host-window-isolation_forest`)

**Cách làm:** học không cần nhãn. Thuật toán dựng 100 cây ngẫu nhiên; điểm nào bị "cô lập" sau ít lần cắt
thì càng bất thường. Ngưỡng là phân vị 1 của điểm trên tập kiểm định.

**Vì sao giữ:** đại diện cho nhóm phương pháp học không giám sát, là nhóm hay được dùng khi không có nhãn.

### 6.3 Window LR (`host-window-lr`) — mô hình chính của đề tài

**Cách làm:** hồi quy logistic có giám sát, nhưng đọc nhiều hơn 5 con số trên. Nó đọc thêm:

- **Độ hiếm trung bình của mẫu log** trong cửa sổ.
- **Số lần xuất hiện của 256 mẫu log phổ biến nhất.**
- **Một vector 24 chiều biểu diễn nội dung chữ của các mẫu** (TF-IDF ký tự 3–5 gram rồi rút gọn bằng SVD).

**Huấn luyện ở đâu:** không huấn luyện trong app. Nó được huấn luyện **một lần** từ `BGL.zip` bằng lệnh:

```bash
.venv/bin/python -m scripts.ml.train_window_model
```

Chia dữ liệu **theo thời gian**, không trộn ngẫu nhiên, để không nhìn trộm tương lai:

| Giai đoạn | Khoảng thời gian | Số cửa sổ | Dùng để |
| --- | --- | ---: | --- |
| Huấn luyện | 03/06 – 01/08/2005 | 1.775.316 | Học |
| Hiệu chỉnh | 18/08 – 01/09/2005 | 131.704 | Chọn ngưỡng |
| Kiểm tra | 09/2005 | 75.470 | Đo, chỉ mở một lần |
| Kiểm tra sau | 10/2005 – 01/2006 | 470.831 | Đo, chỉ mở một lần |

**Ngưỡng** được chọn trên tập hiệu chỉnh theo nguyên tắc: *lấy recall cao nhất mà vẫn giữ tỷ lệ báo nhầm
dưới 0,2%*. Con số 0,2% là "ngân sách báo nhầm", tức là mức phiền toái mà người trực chấp nhận được.

**Mô hình lưu ở** `.local/model_artifacts/window-lr/` gồm `model.joblib` (640 KB) và `manifest.json` ghi
lại mọi thông số, kết quả và mã SHA-256 của tệp mô hình. App **từ chối nạp** mô hình nếu tệp đã bị sửa đổi
so với mã ghi trong manifest.

**Giải thích kết quả:** khi Window LR đánh dấu một cửa sổ, nó ghi lại xác suất và **ba mẫu log đóng góp
nhiều nhất** vào quyết định. Trang Điều tra hiện ra thành câu:

> R17: mô hình Window LR cho 98,7% (điểm 4,32, ngưỡng 3,50) với 46 sự kiện trong cửa sổ.
> Mẫu log nổi bật nhất: "machine check interrupt" ×12.

### 6.4 Chạy detector

**Cách 1, từ giao diện:** Trình xem log → khối **Cảnh báo** → menu **Chạy detector** → chọn
**Xếp job detector luật**, **Xếp job Isolation Forest** hoặc **Xếp job Window LR**. Job vào hàng đợi,
worker nền xử lý; bấm **Kiểm tra job** để xem tiến độ.

**Cách 2, từ API:**

```bash
curl -X POST http://127.0.0.1:PORT/api/v1/detection/jobs -H 'Content-Type: application/json' -H "X-CSRF-Token: $TOKEN" -d '{"dataset_id":1,"idempotency_key":"abc","configuration":{"detector":"lr"}}'
```

**Cách 3, trực tiếp trong Python:**

```bash
.venv/bin/python -c "from app.services.window_detection import run_windows; run_windows(engine, 1, 'key', {'detector': 'lr'})"
```

---

## 7. Gộp bất thường thành sự cố

Một sự cố thật thường tạo ra **nhiều** bất thường: nhiều máy cùng hỏng, hoặc một máy hỏng kéo dài nhiều cửa
sổ. Nếu hiện từng bất thường riêng lẻ thì người trực phải đọc hàng trăm dòng gần như giống nhau.

### 7.1 Quy tắc

Hai bất thường vào chung một sự cố nếu **một trong ba điều** sau đúng:

1. **Trùng hoặc nối tiếp nhau về thời gian** — kể cả khác máy. Nhiều máy hỏng cùng lúc thường là một sự cố.
2. **Cùng máy chủ** và cách nhau không quá **10 phút**.
3. **Cùng thành phần** (service) và cách nhau không quá **10 phút**.

Mỗi sự cố kéo dài **tối đa 60 phút**. Quá đó thì tách thành sự cố mới, để một sự cố không nuốt cả ngày.

Giới hạn kỹ thuật: mỗi lần tải gộp tối đa 5.000 bất thường, hiện 25 sự cố; vượt quá thì trang báo rõ.

### 7.2 Vì sao chọn các con số này

Quy tắc ban đầu chỉ gộp theo **cùng máy**. Thử trên BGL thì 80 bất thường vẫn ra 71 sự cố, gần như không
gộp được gì, vì sự cố BGL hay làm nhiều máy hỏng cùng lúc. Thêm điều kiện trùng thời gian thì ra 10 sự cố.

### 7.3 Đo chất lượng gộp

Chỉ nói "gộp được nhiều" là chưa đủ: gộp bừa cũng ra ít sự cố. Trang Điều tra, khối **Đánh giá so với nhãn
gốc**, đo hai con số bằng nhãn thật của Loghub:

- **Bao nhiêu sự cố chứa ít nhất một cảnh báo thật.** Sự cố không chứa cảnh báo nào là báo nhầm.
- **Độ thuần (purity):** tỷ lệ bất thường có cùng nhãn với đa số trong sự cố của nó. Độ thuần thấp nghĩa là
  đang trộn chung lỗi thật với bình thường.

Hai con số này tính trực tiếp từ dữ liệu đang xem, nên bạn đổi bộ lọc là chúng đổi theo.

---

## 8. Xử lý sự cố

Mỗi sự cố có một ô xử lý trong phần chi tiết (chỉ với dữ liệu MySQL thật):

| Thành phần | Công dụng |
| --- | --- |
| **Trạng thái** | Mới → Đang xử lý → Đã xử lý |
| **Nhận xử lý / Bỏ nhận** | Gán sự cố cho mình hoặc trả lại |
| **Ghi chú** | Tối đa 1000 ký tự, kèm tên người viết và thời gian |

Bấm **Nhận xử lý** thì trạng thái tự chuyển sang "Đang xử lý", vì nhận việc tức là bắt đầu làm.

**Điều đáng chú ý về kỹ thuật:** trạng thái được lưu cho **từng bất thường**, không phải cho "sự cố". Lý do
là sự cố không phải một thực thể cố định: đổi bộ lọc hay khoảng thời gian thì cách gộp đổi theo. Lưu theo
từng bất thường thì dù gộp lại kiểu nào, trạng thái vẫn còn. Khi hiển thị, sự cố lấy trạng thái của lần cập
nhật gần nhất trong nhóm.

Trạng thái do người đặt **được ưu tiên hơn** trạng thái suy ra từ cảnh báo.

Dữ liệu nằm ở hai bảng `anomaly_triage` và `anomaly_notes`; API là `POST /api/v1/incidents/triage`, có
kiểm tra CSRF và quyền truy cập bộ dữ liệu.

---

## 9. Đánh giá và thí nghiệm bỏ nội dung

Mở khối **Đánh giá so với nhãn gốc** ở cuối trang Điều tra.

![Khối Đánh giá: chất lượng gộp sự cố, cảnh báo trùng khoảng huấn luyện, bảng detector và bảng thí nghiệm bỏ nội dung](screenshots/guide/evaluation-panel.png)

### 9.1 Hai bộ dữ liệu và vì sao cần cả hai

Bản demo tạo sẵn **hai** bộ dữ liệu, và sự khác nhau giữa chúng chính là bài học:

| Bộ dữ liệu | Khoảng thời gian | Quan hệ với mô hình |
| --- | --- | --- |
| **BGL demo** | 03–05/06/2005, 60.000 dòng | **Nằm trong** khoảng huấn luyện (03/06 – 01/08/2005) |
| **BGL holdout 09/2005** | 10 ngày của 09/2005, 56.060 dòng | **Ngoài** khoảng huấn luyện |

Trên **BGL demo**, Window LR đạt precision, recall và F1 đều bằng **1,0**. Con số đó **không có giá trị
đánh giá**: mô hình đang được chấm trên chính dữ liệu nó đã học thuộc.

App biết điều này và **tự cảnh báo**. Khi bạn mở khối Đánh giá trên một bộ dữ liệu nằm trong khoảng huấn
luyện, dòng chữ đầu tiên là:

> Bộ dữ liệu này nằm trong khoảng thời gian mô hình Window LR đã học (2005-06-03 đến 2005-08-01).
> Precision và recall bên dưới là kết quả trên chính dữ liệu đã học, không phải đánh giá; hãy dùng bộ dữ
> liệu kiểm tra riêng.

Đổi sang **BGL holdout 09/2005** thì cảnh báo biến mất, và con số lúc đó mới là đánh giá thật.

### 9.2 Kết quả của Window LR

**Lúc huấn luyện**, trên hai giai đoạn mà mô hình chưa từng thấy (đo trong `manifest.json`):

| Giai đoạn | Precision | Recall | F1 | FPR |
| --- | ---: | ---: | ---: | ---: |
| 09/2005 (75.470 cửa sổ) | 99,81% | 99,85% | **0,998** | 0,18% |
| 10/2005 – 01/2006 (470.831 cửa sổ) | 91,35% | 98,05% | **0,946** | 1,12% |

**Trong app**, trên bộ **BGL holdout 09/2005** (37.821 cửa sổ, nằm ngoài khoảng huấn luyện), ba detector
chạy cạnh nhau cho kết quả:

| Detector | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| Window LR | 99,77% | 99,83% | **0,998** |
| Luật đếm | 5,21% | 0,11% | 0,002 |
| Isolation Forest | 0% | 0% | 0,000 |

Khác biệt rất lớn. Nhưng đừng dừng ở đây: hãy đọc tiếp mục 9.3, nó cho biết khác biệt đó đến từ đâu.

### 9.3 Thí nghiệm bỏ nội dung: con số cao đến từ đâu?

**Đây là phần quan trọng nhất về mặt khoa học.** Một kết quả F1 = 0,998 cần được nghi ngờ, không phải khoe.
Nên app huấn luyện **ba mô hình giống hệt nhau**, cùng dữ liệu, cùng ngưỡng, cùng ngân sách báo nhầm, chỉ
khác ở **thứ được phép đọc**:

| Mô hình | Được đọc | F1 (09/2005) | F1 (10/2005–01/2006) |
| --- | --- | ---: | ---: |
| `base-lr` | 5 thống kê cửa sổ, **không có nội dung log** | 0,000 | 0,090 |
| `count-lr` | + mẫu log nào xuất hiện | 0,104 | 0,216 |
| `window-lr` | + **nội dung chữ** của các mẫu đó | **0,998** | **0,946** |

**Kết luận đọc được từ bảng này:** gần như toàn bộ khả năng phát hiện đến từ **nội dung chữ** của dòng log,
không phải từ hình dạng thống kê của cửa sổ.

**Vì sao như vậy:** trong BGL, nhãn cảnh báo do quản trị viên gắn **đi theo loại thông điệp**. Hai mã
`KERNMNTF` và `APPSEV` chiếm 95% số dòng dương của tháng 9. Một mô hình đọc chữ sẽ học chính quy tắc gắn
nhãn đó.

**Điều này có nghĩa là gì:**

- ✅ Mô hình **đúng** là tìm được những cửa sổ có cảnh báo, với tỷ lệ báo nhầm rất thấp.
- ❌ Nó **không chứng minh** mô hình sẽ bắt được một sự cố mới có thông điệp nó chưa từng thấy.
- ❌ Nó **không phải** phát hiện bất thường không giám sát. Nó gần với "phân loại thông điệp có giám sát".

Câu kết luận này được in thẳng trong app, dưới bảng, không giấu trong tài liệu.

### 9.4 Vì sao vẫn giữ cả ba detector

Trang Điều tra chạy cả ba và hiện kết quả cạnh nhau. Mỗi cái mạnh ở chỗ khác:

- **Luật:** giải thích được 100%, không cần huấn luyện, không cần nhãn.
- **Isolation Forest:** không cần nhãn, nên dùng được với dữ liệu chưa ai gắn nhãn.
- **Window LR:** chính xác nhất, nhưng cần nhãn để huấn luyện và chỉ giỏi với loại thông điệp đã gặp.

---

## 10. Bên trong: kiến trúc kỹ thuật

### 10.1 Các thành phần

```
Trình duyệt
    │  HTML (Jinja2) + JSON (fetch)
    ▼
Flask  ──── app/web_*.py       trang HTML
       ──── app/api/*.py       REST API /api/v1/...
       ──── app/services/*.py  nghiệp vụ
    │
    ▼
MySQL 8.4 (26 bảng)  ◄────  Worker nền (scripts/run/worker.py)
                                 │ chạy job detector
                                 ▼
                            app/services/window_detection.py
                            app/services/window_model.py
```

### 10.2 Luồng dữ liệu

```
BGL.zip
  │ app/parsers/bgl.py          tách từng dòng thành trường
  ▼
raw_log_records                 lưu nguyên văn dòng gốc
  │ app/services/bgl_ingestion.py
  ▼
log_events                      đã tách trường: giờ, máy, thành phần, mức, nội dung
  │ aggregate_windows()          gom thành cửa sổ 5 phút theo máy
  ▼
detection_units                 mỗi dòng là một cửa sổ
  │ detector chấm điểm
  ▼
detection_predictions           điểm của mọi cửa sổ
  │ cửa sổ vượt ngưỡng
  ▼
anomaly_outputs                 bất thường, kèm bằng chứng
  │ app/services/incidents.py    gộp theo thời gian và máy
  ▼
sự cố (tính lúc hiển thị, không lưu)
```

**Một điểm thiết kế đáng nói:** sự cố **không được lưu vào bảng**. Chúng được tính lại mỗi lần tải trang,
từ các bất thường trong phạm vi đang xem. Nhờ vậy, đổi bộ lọc là cách gộp đổi theo, luôn hợp lý với những
gì đang nhìn. Giá phải trả là tốn chút CPU mỗi lần tải, nên có giới hạn 5.000 bất thường.

### 10.3 Bảng dữ liệu chính

| Bảng | Nội dung |
| --- | --- |
| `data_sources`, `datasets` | Nguồn và bộ dữ liệu |
| `source_artifacts`, `raw_log_records` | Tệp gốc và từng dòng nguyên văn |
| `log_events` | Dòng log đã tách trường |
| `ground_truth_labels` | Nhãn gốc của Loghub |
| `detection_units`, `unit_events` | Cửa sổ và các sự kiện thuộc nó |
| `detectors`, `detector_versions`, `detector_runs` | Detector, phiên bản cấu hình, lần chạy |
| `detection_predictions` | Điểm của mọi cửa sổ |
| `anomaly_outputs` | Cửa sổ bị đánh dấu, kèm bằng chứng |
| `evaluation_reports` | Precision, recall, F1, FPR của mỗi lần chạy |
| `alert_rules`, `alerts`, `alert_audit`, `alert_decisions` | Cảnh báo và lịch sử |
| `anomaly_triage`, `anomaly_notes` | Trạng thái, người phụ trách, ghi chú |
| `processing_jobs`, `job_schedules` | Hàng đợi job và lịch chạy |
| `users`, `user_datasets` | Tài khoản và quyền truy cập |

### 10.4 Những quyết định an toàn

- **Từ chối mặc định:** không đăng nhập thì chỉ các trang công khai trả lời; mọi truy vấn lọc theo bộ dữ
  liệu được cấp.
- **CSRF:** mọi yêu cầu thay đổi dữ liệu phải kèm token.
- **Tài khoản MySQL của app chỉ có `SELECT, INSERT, UPDATE`.** Quyền `DELETE` chỉ được cấp cho 4 bảng cần
  thiết. Vậy nên một lỗi lập trình cũng không xóa được log.
- **Không tin tệp từ bên ngoài:** mô hình nạp từ joblib chỉ khi mã SHA-256 khớp manifest; tệp tải lên không
  bao giờ được nạp kiểu này.
- **Dữ liệu nhạy cảm được che** trước khi hiển thị (`app/services/redaction.py`).

---

## 11. Kịch bản demo 10 phút

**Chuẩn bị:** chạy `.venv/bin/python -m scripts.run.demo`, đăng nhập, đợi trang Tổng quan hiện ra.

### Phần A — Tổng quan (1 phút)

Chỉ vào hàng thẻ số: 60.000 dòng log, 3.241 sự kiện nghiêm trọng, 2.390 bất thường gộp thành 16 sự cố.
Bấm thẻ **Bất thường** để sang trang Điều tra.

### Phần B — Điều tra, dữ liệu BGL (4 phút)

1. Đọc 4 thẻ số.
2. Chỉ vào biểu đồ: vùng đánh số là sự cố, hình dạng là mức độ. Tick **Hiện lượng log** để so sánh.
3. Mở **sự cố #1**, đọc câu "Vì sao" và dòng log mẫu.
4. Bấm **Xem log** → sang Trình xem log đã lọc sẵn đúng máy, đúng giờ. Quay lại.
5. Ở cột trái tick **Nghiêm trọng**, danh sách lọc ngay.
6. Kéo chuột trên biểu đồ chọn một khoảng, bảng bên dưới thu theo.

### Phần C — Mô hình và tính trung thực (3 phút)

1. Ở cột bộ lọc, mục **Máy dò**, tick **host-window-lr** để chỉ xem kết quả của mô hình chính
   (2.310 bất thường, so với 72 của luật và 8 của Isolation Forest).
2. Mở một sự cố: câu "Vì sao" hiện xác suất và mẫu log đóng góp nhiều nhất.
3. Cuộn xuống cuối, mở **Đánh giá so với nhãn gốc**:
   - Chất lượng gộp sự cố.
   - Bảng F1 của ba detector trên bộ này.
   - **Dòng cảnh báo**: bộ dữ liệu demo nằm trong khoảng huấn luyện, nên F1 = 1,0 ở đây là điểm trên
     dữ liệu đã học, không phải đánh giá.
   - **Bảng thí nghiệm bỏ nội dung** — đây là phần nên nói kỹ:
     *"F1 bằng 0,998 trên dữ liệu chưa từng thấy, nhưng nếu bỏ nội dung chữ đi thì chỉ còn 0,000. Nghĩa là
     mô hình chủ yếu học nội dung thông điệp, không phải học hình dạng bất thường. Chúng tôi viết điều này
     thẳng trong app, không giấu trong tài liệu."*

### Phần D — Dữ liệu mô hình chưa từng thấy (1 phút)

Ở ô **Nguồn**, đổi sang **BGL holdout 09/2005**: 10 ngày của tháng 9/2005, nằm ngoài khoảng huấn luyện.

Mở lại khối **Đánh giá so với nhãn gốc**. Hai điều thay đổi:

1. **Dòng cảnh báo biến mất**, vì bộ này không nằm trong khoảng huấn luyện.
2. Bảng detector cho thấy khác biệt thật, trên 37.821 cửa sổ:
   Window LR **F1 = 0,998**, luật đếm 0,002, Isolation Forest 0,000.

Đây mới là con số đáng tin để nói về mô hình.

### Phần E — Phân tích dữ liệu mới ngay tại chỗ (1 phút)

Menu → **Bộ dữ liệu** → **Phân tích thư mục** → chọn `data/demo/HDFS-hadoop` (5 giây) → **Mở trang điều tra**.

> Khi demo, tránh thư mục `Apache-web-server`: log trải 264 ngày nên ra 101 sự cố rời rạc, nhìn rối.

---

## 12. Vòng kiểm tra

Chạy đủ trước mỗi lần commit.

Lint và kiểu dữ liệu:

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy --platform linux && .venv/bin/mypy --platform win32
```

Kiểm thử đơn vị (không cần cơ sở dữ liệu):

```bash
.venv/bin/python -B -m unittest discover -s tests
```

Kiểm thử giao diện bằng trình duyệt thật:

```bash
LOGSENSE_BROWSER_CHANNEL=msedge .venv/bin/python -m scripts.qa.qa_workbench_browser
```

```bash
LOGSENSE_BROWSER_CHANNEL=msedge .venv/bin/python scripts/qa/qa_investigation_v2.py
```

Kiểm thử trên MySQL thật, trong container tạm (xóa sau khi xong):

```bash
ROOT=$(openssl rand -hex 16); APPPW=$(openssl rand -hex 16); docker run -d --name hlogsen-mysql-test -p 127.0.0.1:3307:3306 -e MYSQL_ROOT_PASSWORD=$ROOT -e MYSQL_DATABASE=logsense_dev -e MYSQL_USER=logsense -e MYSQL_PASSWORD=$APPPW mysql:8.4 --character-set-server=utf8mb4 --collation-server=utf8mb4_0900_as_cs
```

```bash
export MYSQL_ADMIN_URL=mysql+pymysql://root:$ROOT@127.0.0.1:3307/mysql DATABASE_URL=mysql+pymysql://logsense:$APPPW@127.0.0.1:3307/logsense_dev MYSQL_GRANT_HOST=% && PYTHONPATH=tests .venv/bin/python -B -m scripts.qa.verify_mysql
```

```bash
docker rm -f hlogsen-mysql-test
```

Đạt khi `verify_mysql` in `"mysql_integration": "PASS"`.

---

## 13. Giới hạn đã biết

Phần này liệt kê thẳng những chỗ chưa làm được, để không ai hiểu nhầm phạm vi.

| # | Giới hạn | Chi tiết |
| --- | --- | --- |
| 1 | **Chỉ BGL có nhãn** | 5 thư mục demo còn lại không có nhãn, nên không đo được chất lượng trên chúng |
| 1b | **Bộ demo nằm trong khoảng huấn luyện** | Kết quả của Window LR trên bộ **BGL demo** là kết quả trên dữ liệu đã học. App có cảnh báo; chỉ nên đọc con số của bộ **BGL holdout 09/2005** |
| 2 | **Mô hình học nội dung thông điệp** | Xem [mục 9.3](#93-thí-nghiệm-bỏ-nội-dung-con-số-cao-đến-từ-đâu). Không có bằng chứng nó bắt được sự cố với thông điệp lạ |
| 3 | **Chưa dùng được cho dữ liệu khác BGL** | Window LR gắn với từ vựng của BGL. Bộ dữ liệu khác chỉ chạy được detector luật và Isolation Forest |
| 4 | **Không xử lý log thời gian thực** | Chỉ phân tích dữ liệu đã nhập. Chế độ "Trực tiếp" chỉ làm mới truy vấn |
| 5 | **Gộp sự cố là heuristic** | Ba quy tắc trong [mục 7](#7-gộp-bất-thường-thành-sự-cố) do người đặt, không phải học được. Đã đo chất lượng nhưng chưa tối ưu tham số |
| 6 | **Email chỉ ghi ra tệp** | Trừ khi cấu hình SMTP thật |
| 7 | **Một máy, một người** | Chưa thử nhiều người dùng đồng thời hay nhiều máy chủ |
| 8 | **Ngân sách báo nhầm vượt ở giai đoạn sau** | 1,12% so với mục tiêu 0,2%. Tài liệu nghiên cứu ghi rõ đây là **NO-GO** cho việc bật cảnh báo thật |

---

## 14. Xử lý sự cố khi chạy

| Hiện tượng | Nguyên nhân và cách sửa |
| --- | --- |
| `command not found: python` | Chưa kích hoạt môi trường. Dùng `.venv/bin/python` thay cho `python` |
| `docker: command not found` | Chạy `export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"` |
| App báo "Tài khoản cần cơ sở dữ liệu MySQL" | Docker Desktop chưa bật, hoặc container đã dừng. Chạy lại lệnh demo |
| Đăng nhập sai mật khẩu | Dùng `reset-password` ở [mục 3](#3-tài-khoản-và-đăng-nhập) |
| Job nằm mãi ở "Đang chờ" | Worker chưa chạy. Lệnh demo tự bật; nếu chạy tay thì xem [mục 2.5](#25-chạy-bằng-tay-không-dùng-lệnh-demo) |
| Nút "Queue Window LR" báo lỗi | Chưa huấn luyện mô hình: chạy `python -m scripts.ml.train_window_model` |
| "The Window LR model file changed after training" | Tệp `model.joblib` đã bị sửa. Huấn luyện lại |
| Bộ dữ liệu trống sau khi chạy demo | Thiếu `data/raw/BGL.zip`. Xem [mục 2.2](#22-cài-lần-đầu) |
| Trang Điều tra không có sự cố nào | Chưa chạy detector nào, hoặc bộ lọc đang quá hẹp. Bấm "Xóa bộ lọc" |
| Log hiện bằng font kiểu máy đánh chữ | Đã sửa; nếu vẫn thấy, xóa bộ nhớ đệm của trình duyệt (Ctrl+Shift+R) |

**Nhật ký:**

- Worker: `.local/demo/worker.log`
- Nhập tệp tải lên: `.local/demo/ingestion.log`
- Email: `~/.h-logsen/outbox/*.eml`

---

## Tài liệu liên quan

| Tệp | Nội dung |
| --- | --- |
| `docs/development/RUN_DEMO_VI.md` | Bản hướng dẫn chạy ngắn gọn |
| `docs/ml/BGL_WINDOW_BASELINE_RESULTS_VI.md` | Kết quả nghiên cứu đầy đủ trên toàn bộ BGL |
| `docs/ml/ISOLATION_FOREST_AUDIT.md` | Kiểm toán Isolation Forest |
| `docs/database/ARCHITECTURE.md` | Kiến trúc cơ sở dữ liệu |
| `docs/database/API.md` | Mô tả API |
| `docs/releases/GRADUATION_THESIS_ROADMAP_VI.md` | Lộ trình và tiêu chí nghiệm thu |
