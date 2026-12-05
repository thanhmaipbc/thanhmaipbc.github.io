import hashlib
import os
import re
import time
from datetime import datetime, timezone
from typing import Literal

import httpx
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_SECRET_KEY = os.environ["SUPABASE_SECRET_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

HEADERS_DB = {
    "apikey": SUPABASE_SECRET_KEY,
    "Content-Type": "application/json",
    "Prefer": "resolution=merge-duplicates",
}

gemini_client = genai.Client(api_key=GEMINI_API_KEY)


class SeedMaterialItem(BaseModel):
    title: str = Field(description="Tên tác phẩm, bài thơ, câu ca dao/tục ngữ hoặc truyện")
    grade: Literal["1-5", "6", "7", "8", "9"] = Field(description="Khối lớp phù hợp nhất: '1-5', '6', '7', '8', hoặc '9'")
    grade_label: str = Field(description="Nhãn khối lớp, ví dụ: 'Tiểu học (Lớp 1 - 5)', 'Ngữ văn Lớp 6'")
    category: Literal["tho", "tucngu", "cotich", "truyen", "nghiluan"] = Field(
        description="Thể loại: 'tho' (Thơ ca), 'tucngu' (Ca dao & Tục ngữ), 'cotich' (Truyện cổ tích & Ngụ ngôn), 'truyen' (Truyện & Ký), 'nghiluan' (Nghị luận & Bài giảng)"
    )
    category_label: str = Field(
        description="Nhãn thể loại: 'Thơ ca Việt Nam', 'Ca dao & Tục ngữ', 'Truyện cổ tích & Ngụ ngôn', 'Truyện & Ký văn học', hoặc 'Bài giảng & Nghị luận'"
    )
    topic: Literal["giadinh", "thiennhien", "quehuong", "nhanai", "kynangso"] = Field(
        description="Chủ đề: 'giadinh', 'thiennhien', 'quehuong', 'nhanai', hoặc 'kynangso'"
    )
    topic_label: str = Field(
        description="Nhãn chủ đề: 'Gia đình & Cội nguồn', 'Thiên nhiên & Môi trường', 'Quê hương & Lịch sử', 'Lòng nhân ái & Ứng xử', hoặc 'Kỹ năng số & Tương lai'"
    )
    author_or_source: str = Field(description="Tên tác giả hoặc 'Văn học dân gian Việt Nam'")
    quote_or_excerpt: str = Field(description="2-4 câu thơ/văn/ca dao tiêu biểu nhất")
    summary: str = Field(description="Tóm tắt nội dung và giá trị giáo dục trong 2-3 câu")
    full_content: str = Field(
        description="Nguyên văn đầy đủ bài thơ, chùm ca dao/tục ngữ kèm giải nghĩa, hoặc bản kể trọn vẹn súc tích của truyện cổ tích/ngụ ngôn (300-800 từ)"
    )
    lesson_link: str = Field(
        description="Kết nối trực tiếp với bài học trong sách Ngữ văn lớp 6, 7 hoặc 8 bộ Kết nối tri thức với cuộc sống (GDPT 2018)"
    )
    classroom_activity: str = Field(
        description="Gợi ý 1 hoạt động Khởi động, Trò chơi hoặc Đóng vai trong 3-5 phút áp dụng ngay trên lớp"
    )
    prompt_question: str = Field(description="1 câu hỏi gợi mở tư duy cho học sinh THCS")


class BatchResponse(BaseModel):
    items: list[SeedMaterialItem]


# Các gói chủ đề cần AI tổng hợp và nạp hàng loạt vào kho
SEED_BATCHES = [
    ("Ca dao & Tục ngữ Việt Nam về tình cảm gia đình, công cha nghĩa mẹ, anh em", 15),
    ("Ca dao & Tục ngữ Việt Nam về lòng nhân ái, đoàn kết, trọng nghĩa tình, tôn sư trọng đạo", 15),
    ("Ca dao & Tục ngữ Việt Nam về thiên nhiên, lao động sản xuất, kinh nghiệm thời tiết", 12),
    ("Truyện cổ tích Việt Nam tiêu biểu (Tấm Cám, Thạch Sanh, Cây khế, Sự tích trầu cau, Cây tre trăm đốt, Em bé thông minh, Sọ Dừa, Bánh chưng bánh giầy, Sơn Tinh Thủy Tinh, Thánh Gióng)", 12),
    ("Truyện ngụ ngôn Việt Nam và thế giới kinh điển trong chương trình Ngữ văn (Ếch ngồi đáy giếng, Thầy bói xem voi, Đẽo cày giữa đường, Chân Tay Tai Mắt Miệng, Rùa và Thỏ, Kiến và Ve sầu, Gà trống và Cáo, Hai người bạn đồng hành và con gấu)", 12),
    ("Thơ ca Việt Nam hiện đại và trung đại chọn lọc từ Lớp 1 đến Lớp 9 (Hạt gạo làng ta, Tre Việt Nam, Quê hương, Bếp lửa, Đồng chí, Bài thơ về tiểu đội xe không kính, Mùa xuân nho nhỏ, Viếng lăng Bác, Sang thu, Ánh trăng)", 12),
    ("Truyện ngắn và Ký Việt Nam giàu giá trị nhân văn từ Lớp 1 đến Lớp 9 (Dế Mèn phiêu lưu ký, Gió lạnh đầu mùa, Bức tranh của em gái tôi, Lặng lẽ Sa Pa, Chiếc lược ngà, Làng, Những ngôi sao xa xôi, Cô bé bán diêm)", 10),
    ("Văn bản nghị luận và thông tin kinh điển trong Ngữ văn THCS (Bức thư của thủ lĩnh da đỏ, Tinh thần yêu nước của nhân dân ta, Đức tính giản dị của Bác Hồ, Ý nghĩa văn chương, Hịch tướng sĩ, Nước Đại Việt ta)", 10),
]


def make_slug(title: str, category: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")[:50]
    digest = hashlib.sha1(f"{category}:{title}".encode("utf-8")).hexdigest()[:8]
    return f"seed-{clean}-{digest}" if clean else f"seed-{digest}"


def generate_batch(topic_desc: str, count: int) -> list[SeedMaterialItem]:
    prompt = f"""
Bạn là chuyên gia biên soạn học liệu Ngữ văn phổ thông Việt Nam (Lớp 1 - Lớp 9) theo chương trình GDPT 2018 (bộ sách Kết nối tri thức với cuộc sống).
Hãy biên soạn danh sách {count} học liệu chuẩn xác, giàu giá trị sư phạm thuộc nhóm sau:
"{topic_desc}"

Yêu cầu bắt buộc:
- Văn bản thơ, ca dao, tục ngữ phải trích dẫn chính xác từng câu chữ truyền thống.
- Truyện cổ tích, truyện ngụ ngôn phải có phần full_content kể lại trọn vẹn, mạch lạc, hấp dẫn để giáo viên và học sinh đọc trực tiếp trên lớp.
- Hoạt động lớp học (classroom_activity) gói gọn trong 3-5 phút (trò chơi, đóng vai, giải mã) để giáo viên dùng trong tiết dạy 45 phút.
- Không dùng dấu gạch ngang dài (em-dash/en-dash), chỉ dùng dấu gạch nối đơn (-), dấu phẩy hoặc dấu chấm.
"""
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BatchResponse,
            temperature=0.25,
        ),
    )
    if not response.text:
        return []
    parsed = BatchResponse.model_validate_json(response.text)
    return parsed.items


def upsert_batch(items: list[SeedMaterialItem]) -> int:
    if not items:
        return 0
    now_iso = datetime.now(timezone.utc).isoformat()
    rows = []
    for it in items:
        rows.append({
            "slug": make_slug(it.title, it.category),
            "title": it.title,
            "grade": it.grade,
            "grade_label": it.grade_label,
            "category": it.category,
            "category_label": it.category_label,
            "topic": it.topic,
            "topic_label": it.topic_label,
            "author_or_source": it.author_or_source,
            "quote_or_excerpt": it.quote_or_excerpt,
            "summary": it.summary,
            "full_content": it.full_content,
            "lesson_link": it.lesson_link,
            "classroom_activity": it.classroom_activity,
            "prompt_question": it.prompt_question,
            "source_url": None,
            "updated_at": now_iso,
        })

    resp = httpx.post(
        f"{SUPABASE_URL}/rest/v1/materials?on_conflict=slug",
        headers=HEADERS_DB,
        json=rows,
        timeout=30.0,
    )
    if resp.status_code not in (200, 201, 204):
        print(f"Lỗi upsert batch ({resp.status_code}): {resp.text[:300]}")
        return 0
    return len(rows)


def main():
    total_inserted = 0
    for idx, (desc, count) in enumerate(SEED_BATCHES, start=1):
        print(f"[{idx}/{len(SEED_BATCHES)}] Đang tạo {count} học liệu: {desc[:65]}...")
        try:
            items = generate_batch(desc, count)
            saved = upsert_batch(items)
            total_inserted += saved
            print(f"  -> Đã nạp thành công {saved} bản ghi vào Supabase.")
        except Exception as exc:
            print(f"  ! Lỗi ở gói {idx}: {exc}")
        time.sleep(3.0)

    print(f"HOÀN TẤT! Tổng cộng đã nạp {total_inserted} học liệu nền tảng vào Supabase.")


if __name__ == "__main__":
    main()
