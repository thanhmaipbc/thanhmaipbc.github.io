import hashlib
import os
import re
import time
from datetime import datetime, timezone
from typing import Literal, Optional

import feedparser
import httpx
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_SECRET_KEY = os.environ["SUPABASE_SECRET_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TRIGGERED_BY = os.environ.get("TRIGGERED_BY", "schedule")

HEADERS_DB = {
    "apikey": SUPABASE_SECRET_KEY,
    "Authorization": f"Bearer {SUPABASE_SECRET_KEY}",
    "Content-Type": "application/json",
}

HEADERS_HTTP = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; NguVanEduBot/1.0; +https://thanhmaipbc.github.io)"
    )
}

gemini_client = genai.Client(api_key=GEMINI_API_KEY)


class MaterialSchema(BaseModel):
    is_suitable: bool = Field(
        description="True nếu bài viết phù hợp làm ngữ liệu Ngữ văn lớp 1-9 hoặc dẫn chứng nghị luận xã hội tích cực cho học sinh THCS; False nếu là tin giật gân, bạo lực, quảng cáo hoặc không liên quan giáo dục."
    )
    title: str = Field(description="Tiêu đề ngắn gọn, chuẩn xác của tác phẩm hoặc sự kiện")
    grade: Literal["1-5", "6", "7", "8", "9", "news"] = Field(
        description="Phân loại khối lớp phù hợp nhất: '1-5' (Tiểu học), '6', '7', '8', '9', hoặc 'news' (Thời sự & Đời sống)"
    )
    grade_label: str = Field(
        description="Nhãn hiển thị khối lớp, ví dụ: 'Tiểu học (Lớp 1 - 5)', 'Ngữ văn Lớp 7', hoặc 'Thời sự & Đời sống'"
    )
    category: Literal["tho", "truyen", "nghiluan", "thoisu"] = Field(
        description="Thể loại: 'tho' (Thơ ca), 'truyen' (Truyện & Ký), 'nghiluan' (Nghị luận & Thông tin), 'thoisu' (Dẫn chứng Thời sự)"
    )
    category_label: str = Field(
        description="Nhãn thể loại: 'Thơ ca & Ca dao', 'Truyện & Ký', 'Nghị luận & Thông tin', hoặc 'Dẫn chứng Thời sự'"
    )
    topic: Literal["giadinh", "thiennhien", "quehuong", "nhanai", "kynangso"] = Field(
        description="Chủ đề: 'giadinh', 'thiennhien', 'quehuong', 'nhanai', hoặc 'kynangso'"
    )
    topic_label: str = Field(
        description="Nhãn chủ đề: 'Gia đình & Cội nguồn', 'Thiên nhiên & Môi trường', 'Quê hương & Lịch sử', 'Lòng nhân ái & Ứng xử', hoặc 'Kỹ năng số & Tương lai'"
    )
    author_or_source: str = Field(description="Tên tác giả văn học hoặc tên báo/nguồn tin")
    quote_or_excerpt: str = Field(
        description="Trích dẫn 2-4 câu thơ/văn tiêu biểu hoặc thông tin cốt lõi đắt giá nhất (tối đa 300 ký tự)"
    )
    summary: str = Field(
        description="Tóm tắt nội dung và giá trị giáo dục trong 2-3 câu rõ ràng, súc tích"
    )
    lesson_link: str = Field(
        description="Gợi ý kết nối trực tiếp với bài học/chủ đề sách Ngữ văn lớp 6, 7 hoặc 8 bộ Kết nối tri thức với cuộc sống (GDPT 2018)"
    )
    classroom_activity: str = Field(
        description="Đề xuất 1 hoạt động Khởi động, Trò chơi hoặc Đóng vai ngắn gọn trong 3-5 phút áp dụng được ngay trên lớp"
    )
    prompt_question: str = Field(
        description="1 câu hỏi gợi mở kích thích tư duy phản biện cho học sinh THCS"
    )


def make_slug(title: str, source_url: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")[:45]
    digest = hashlib.sha1(source_url.encode("utf-8")).hexdigest()[:8]
    return f"{clean}-{digest}" if clean else f"item-{digest}"


def create_sync_log(triggered_by: str) -> Optional[str]:
    resp = httpx.post(
        f"{SUPABASE_URL}/rest/v1/sync_logs",
        headers={**HEADERS_DB, "Prefer": "return=representation"},
        json={
            "triggered_by": triggered_by,
            "status": "running",
            "items_added": 0,
            "note": "Đang thu thập dữ liệu từ các nguồn RSS/Website...",
        },
        timeout=20.0,
    )
    if resp.status_code in (200, 201) and resp.json():
        return resp.json()[0]["id"]
    return None


def update_sync_log(log_id: Optional[str], status: str, items_added: int, note: str):
    if not log_id:
        return
    httpx.patch(
        f"{SUPABASE_URL}/rest/v1/sync_logs?id=eq.{log_id}",
        headers=HEADERS_DB,
        json={"status": status, "items_added": items_added, "note": note},
        timeout=20.0,
    )


def fetch_active_sources() -> list[dict]:
    resp = httpx.get(
        f"{SUPABASE_URL}/rest/v1/crawl_sources?is_active=eq.true&select=*",
        headers=HEADERS_DB,
        timeout=20.0,
    )
    resp.raise_for_status()
    return resp.json()


def extract_clean_text(url: str, fallback_summary: str = "") -> str:
    try:
        r = httpx.get(url, headers=HEADERS_HTTP, follow_redirects=True, timeout=15.0)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        paragraphs = [
            p.get_text(" ", strip=True)
            for p in soup.find_all("p")
            if len(p.get_text(strip=True)) > 40
        ]
        text = "\n".join(paragraphs[:12])
        return text[:3500] if text else fallback_summary
    except Exception:
        return fallback_summary


def analyze_with_gemini(raw_title: str, raw_text: str, source_name: str) -> Optional[MaterialSchema]:
    prompt = f"""
Bạn là chuyên gia sư phạm Ngữ văn THCS (lớp 6, 7, 8) giảng dạy theo bộ sách 'Kết nối tri thức với cuộc sống' (Chương trình GDPT 2018 của Bộ GD&ĐT).
Hãy phân tích bài viết/ngữ liệu sau để chuyển hóa thành tư liệu giảng dạy hoặc dẫn chứng nghị luận xã hội cho học sinh lớp 1-9.

Yêu cầu bắt buộc:
- Chỉ chọn nội dung tích cực, nhân văn, phù hợp lứa tuổi học sinh phổ thông (môi trường, gia đình, quê hương, lòng nhân ái, kỹ năng số an toàn, tác phẩm thơ/truyện trong chương trình).
- Hoạt động lớp học (classroom_activity) phải gói gọn trong 3-5 phút để giáo viên chèn vào tiết dạy 45 phút mà không làm cháy giáo án.
- Không dùng dấu gạch ngang dài (em-dash/en-dash), chỉ dùng dấu gạch nối đơn (-), dấu phẩy hoặc dấu chấm.

Nguồn: {source_name}
Tiêu đề gốc: {raw_title}
Nội dung trích xuất:
{raw_text}
"""
    try:
        response = gemini_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=MaterialSchema,
                temperature=0.3,
            ),
        )
        if not response.text:
            return None
        return MaterialSchema.model_validate_json(response.text)
    except Exception as exc:
        print(f"Gemini error for '{raw_title}': {exc}")
        return None


def upsert_material(item: MaterialSchema, source_url: str) -> bool:
    payload = {
        "slug": make_slug(item.title, source_url),
        "title": item.title,
        "grade": item.grade,
        "grade_label": item.grade_label,
        "category": item.category,
        "category_label": item.category_label,
        "topic": item.topic,
        "topic_label": item.topic_label,
        "author_or_source": item.author_or_source,
        "quote_or_excerpt": item.quote_or_excerpt,
        "summary": item.summary,
        "lesson_link": item.lesson_link,
        "classroom_activity": item.classroom_activity,
        "prompt_question": item.prompt_question,
        "source_url": source_url,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = httpx.post(
        f"{SUPABASE_URL}/rest/v1/materials?on_conflict=slug",
        headers={**HEADERS_DB, "Prefer": "resolution=merge-duplicates"},
        json=payload,
        timeout=20.0,
    )
    if resp.status_code not in (200, 201, 204):
        print(f"Upsert failed ({resp.status_code}): {resp.text}")
        return False
    return True


def main():
    log_id = create_sync_log(TRIGGERED_BY)
    total_saved = 0

    try:
        sources = fetch_active_sources()
        if not sources:
            update_sync_log(log_id, "success", 0, "Chưa có nguồn crawl nào đang bật trong crawl_sources.")
            return

        for src in sources:
            src_url = src["url"]
            src_name = src["name"]
            print(f"Đang quét nguồn: {src_name} ({src_url})")

            feed = feedparser.parse(src_url)
            entries = feed.entries[:5]  # Lấy tối đa 5 bài mới nhất mỗi nguồn để tiết kiệm quota

            for entry in entries:
                entry_title = entry.get("title", "").strip()
                entry_link = entry.get("link", "").strip()
                entry_desc = BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)

                if not entry_title or not entry_link:
                    continue

                full_text = extract_clean_text(entry_link, fallback_summary=entry_desc)
                structured = analyze_with_gemini(entry_title, full_text, src_name)

                if structured and structured.is_suitable:
                    if upsert_material(structured, entry_link):
                        total_saved += 1
                        print(f"  + Đã lưu: {structured.title} [{structured.grade_label}]")
                time.sleep(1.5)

            # Cập nhật thời gian quét gần nhất của nguồn
            httpx.patch(
                f"{SUPABASE_URL}/rest/v1/crawl_sources?id=eq.{src['id']}",
                headers=HEADERS_DB,
                json={"last_crawled_at": datetime.now(timezone.utc).isoformat()},
                timeout=15.0,
            )

        update_sync_log(
            log_id,
            "success",
            total_saved,
            f"Hoàn tất đồng bộ {total_saved} học liệu/dẫn chứng mới từ {len(sources)} nguồn.",
        )
        print(f"Hoàn tất! Tổng số mục đã lưu: {total_saved}")

    except Exception as exc:
        print(f"Lỗi nghiêm trọng: {exc}")
        update_sync_log(log_id, "failed", total_saved, f"Lỗi chạy crawler: {str(exc)[:250]}")
        raise


if __name__ == "__main__":
    main()
