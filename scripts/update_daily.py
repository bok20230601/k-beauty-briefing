#!/usr/bin/env python3
"""
K-뷰티 데일리 브리핑 자동 갱신 스크립트 (매일 오전 10:00 KST)
- 환경변수 GEMINI_API_KEY(GitHub Secrets)를 읽어 Gemini API를 호출합니다.
- 아래 RSS/검색 수집 함수를 확장해 실제 공고·교육 목록을 주입하면
  공백 포함 1,000자 이내, 공식 링크 포함, 중복 제거된 data/reports.json을 갱신합니다.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

DATA_PATH = Path("data/reports.json")
MAX_REPORTS_KEEP = 30
MAX_CHARS = 1000
KST = timezone(timedelta(hours=9))
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def format_report_text(report: dict[str, Any]) -> str:
    """웹 앱과 동일한 규칙으로 본문 글자 수(공백·줄바꿈 포함)를 계산합니다."""
    lines = [
        f"■ K-뷰티 데일리 브리핑 ({report['fullDate']} {report['updateTime']})",
        "",
        "[한 줄 요약]",
        report["summary"],
        "",
        f"[주요 채용 {len(report['jobs'])}건]",
        *[
            f"{i + 1}. {j['company']} | {j['title']} ({j['region']}, {j['deadline']})"
            for i, j in enumerate(report["jobs"])
        ],
        "",
        f"[주목할 무료·국비 교육 {len(report['edu'])}건]",
        *[
            f"{i + 1}. {e['org']} | {e['title']} ({e['fundingType']}, {e['region']}, {e['schedule']})"
            for i, e in enumerate(report["edu"])
        ],
        "",
        "[마감 임박 · 실천 팁]",
        report["actionTip"],
    ]
    return "\n".join(lines)


def collect_raw_sources() -> str:
    """
    [확장 포인트] 사람인·고용24·올코스 RSS 또는 공공데이터 API 결과를 여기에 연결하세요.
    예) feedparser로 RSS를 파싱하거나 requests.get()으로 OpenAPI JSON을 받아 문자열로 합칩니다.
    기본 상태에서는 Gemini Google Search grounding 도구 또는 안내 텍스트를 사용합니다.
    """
    return (
        "수집 대상: (1) 사람인·잡코리아 뷰티 채용(헤어, 메이크업, 피부·에스테틱, 화장품 마케팅/MD/R&D) "
        "(2) 고용24(work24.go.kr) 국민내일배움카드 미용 국비지원 과정 "
        "(3) 대한화장품산업연구원 올코스(allcos.biz) 및 지자체·협회 무료 교육/세미나"
    )


def call_gemini_api(prompt: str, api_key: str) -> dict[str, Any]:
    """외부 패키지 설치 없이 표준 라이브러리 urllib로 Gemini REST API를 호출합니다."""
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        # Google Search grounding이 활성화된 키라면 아래 tools 주석을 해제해 실시간 웹 검색을 사용하세요.
        # "tools": [{"google_search": {}}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }

    req = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=60) as resp:
        result = json.loads(resp.read().decode("utf-8"))

    text = result["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def deduplicate_items(
    new_items: list[dict[str, Any]],
    existing_keys: set[tuple[str, str]],
    owner_field: str,
) -> list[dict[str, Any]]:
    """이전 리포트와 (기업·기관명, 제목)이 겹치는 항목을 제거합니다."""
    cleaned = []
    for item in new_items:
        owner = str(item.get(owner_field, "")).strip()
        title = str(item.get("title", "")).strip()
        key = (owner, title)
        url = str(item.get("url", "")).strip()
        if not owner or not title or not url.startswith(("https://", "http://")):
            continue
        if key in existing_keys:
            continue
        existing_keys.add(key)
        cleaned.append(item)
    return cleaned


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY 환경변수가 설정되지 않았습니다.", file=sys.stderr)
        return 1

    now = datetime.now(KST)
    date_id = now.strftime("%Y-%m-%d")
    wd = WEEKDAYS_KO[now.weekday()]
    short_date = f"{now.strftime('%m.%d')} ({wd})"
    full_date = f"{date_id} ({wd})"

    # 기존 reports.json 로드
    if DATA_PATH.exists():
        store = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    else:
        store = {
            "meta": {"title": "K-뷰티 데일리 브리핑", "schedule": "매일 오전 10:00 KST", "maxChars": MAX_CHARS},
            "reports": [],
        }

    existing_reports: list[dict[str, Any]] = store.get("reports", [])
    if any(r.get("id") == date_id and not r.get("isSample") for r in existing_reports):
        print(f"SKIP: {date_id} 리포트가 이미 존재합니다.")
        return 0

    existing_job_keys = {
        (str(j.get("company", "")).strip(), str(j.get("title", "")).strip())
        for r in existing_reports if not r.get("isSample")
        for j in r.get("jobs", [])
    }
    existing_edu_keys = {
        (str(e.get("org", "")).strip(), str(e.get("title", "")).strip())
        for r in existing_reports if not r.get("isSample")
        for e in r.get("edu", [])
    }

    raw_context = collect_raw_sources()
    prompt = f"""
오늘은 {full_date} 오전 10:00 KST입니다.
아래 참고 소스를 바탕으로 K-뷰티 데일리 브리핑 JSON 객체를 생성하세요.

[참고 소스]
{raw_context}

[반드시 지켜야 할 규칙]
1. jobs는 정확히 3건, edu는 정확히 3건을 포함하세요.
2. url은 반드시 검증된 공식 도메인(https://...)만 넣고, 추측 URL은 절대 생성하지 마세요.
3. 전체 한국어 리포트 본문(요약 + 채용 3건 + 교육 3건 + 팁)은 공백 포함 1,000자 이하여야 합니다.
4. category는 다음 중 하나만 사용하세요: 마케팅·MD, 헤어·메이크업, 피부·에스테틱, 네일·자격증, 규제·세미나

[반환 JSON 스키마]
{{
  "summary": "한 줄 요약 (70자 이내)",
  "actionTip": "마감 임박·실천 팁 1문장 (80자 이내)",
  "hashtags": "#K뷰티채용 #뷰티국비지원 ...",
  "jobs": [
    {{
      "company": "기업명",
      "title": "채용 공고 제목",
      "category": "마케팅·MD",
      "region": "서울 강남구",
      "deadline": "~2027.01.31 또는 상시",
      "sourceName": "사람인",
      "url": "https://...",
      "note": "짧은 핵심 요약"
    }}
  ],
  "edu": [
    {{
      "org": "기관명",
      "title": "교육 과정명",
      "category": "네일·자격증",
      "fundingType": "국민내일배움카드 또는 공공기관 무료",
      "region": "서울 노원구",
      "schedule": "MM.DD 개강 (시간)",
      "cost": "무료 또는 자부담 금액",
      "sourceName": "고용24",
      "url": "https://..."
    }}
  ]
}}
""".strip()

    generated = call_gemini_api(prompt, api_key)

    jobs = deduplicate_items(generated.get("jobs", []), existing_job_keys, "company")[:3]
    edu = deduplicate_items(generated.get("edu", []), existing_edu_keys, "org")[:3]
    for i, j in enumerate(jobs, start=1):
        j["id"] = f"j-{date_id}-{i}"
    for i, e in enumerate(edu, start=1):
        e["id"] = f"e-{date_id}-{i}"

    if not jobs or not edu:
        print("WARN: 유효한(중복 제거 후 공식 URL 포함) 채용 또는 교육 항목이 없어 갱신을 건너뜁니다.")
        return 0

    new_report = {
        "id": date_id,
        "shortDate": short_date,
        "fullDate": full_date,
        "updateTime": "오전 10:00 KST",
        "isSample": False,
        "tagLabel": "최신",
        "summary": str(generated.get("summary", "")).strip(),
        "hashtags": str(generated.get("hashtags", "#K뷰티채용 #뷰티국비지원")).strip(),
        "actionTip": str(generated.get("actionTip", "")).strip(),
        "jobs": jobs,
        "edu": edu,
    }

    # 1,000자 제한 검증 및 안전 트리밍
    char_len = len(format_report_text(new_report))
    if char_len > MAX_CHARS:
        overflow = char_len - MAX_CHARS + 5
        new_report["actionTip"] = new_report["actionTip"][: max(20, len(new_report["actionTip"]) - overflow)].rstrip() + "…"
        char_len = len(format_report_text(new_report))

    store["meta"]["lastUpdated"] = now.isoformat(timespec="seconds")
    # 맨 앞에 최신 리포트 추가, 최대 MAX_REPORTS_KEEP건 유지
    store["reports"] = [new_report] + existing_reports
    store["reports"] = store["reports"][:MAX_REPORTS_KEEP]

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: {date_id} 리포트 저장 완료 ({char_len} / {MAX_CHARS}자)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
