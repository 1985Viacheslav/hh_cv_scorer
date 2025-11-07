import os
from datetime import datetime
from typing import Dict, List

import pdfkit
import streamlit as st
from dotenv import load_dotenv
from markdown import markdown as md_to_html
from openai import OpenAI

from parse_hh import get_html, extract_vacancy_data, extract_resume_data


load_dotenv()


def ensure_state_defaults() -> None:
    if "resume_count" not in st.session_state:
        st.session_state.resume_count = 1
        st.session_state["resume_url_0"] = ""
    st.session_state.setdefault("analysis_report", None)
    st.session_state.setdefault("analysis_error", None)
    st.session_state.setdefault("pdf_bytes", None)
    st.session_state.setdefault("pdf_error", None)
    st.session_state.setdefault("parsed_candidates", [])


def add_resume_field() -> None:
    idx = st.session_state.resume_count
    st.session_state[f"resume_url_{idx}"] = ""
    st.session_state.resume_count += 1


def remove_resume_field() -> None:
    idx = st.session_state.resume_count - 1
    if idx <= 0:
        return
    st.session_state.pop(f"resume_url_{idx}", None)
    st.session_state.resume_count -= 1


@st.cache_resource
def get_client():
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("Переменная окружения OPENAI_API_KEY не найдена.")
    return OpenAI(api_key=api_key)


SYSTEM_PROMPT = """
Ты — эксперт по найму в технологической компании. Проанализируй вакансию и кандидатов из предоставленного списка. Строго следуй инструкции:

1. Для каждого кандидата из блока «## КАНДИДАТЫ» создай раздел `## Кандидат: <Имя или Кандидат #N>` с подпунктами:
   - ### Краткий вывод (2–3 предложения).
   - ### Ключевые требования вакансии.
   - ### Матрица соответствия — Markdown-таблица `| Требование | Наличие у кандидата | Комментарий |` со статусами «соответствует», «частично», «нет».
   - ### Сильные стороны (маркированный список).
   - ### Зоны риска (маркированный список).
   - ### Критерии и веса — определи веса (в сумме 100%) для технических навыков, релевантного опыта, soft skills/коммуникации, отраслевого контекста, качества резюме. Покажи таблицу `| Критерий | Вес (%) | Оценка 0–10 | Вклад в итог |` и формулу итогового балла.
   - ### Оценка качества резюме (1–10) с пояснением.
   Заверши раздел строкой `Итоговая оценка: X/10`.

2. После всех разделов, если кандидатов больше одного, добавь `## Сравнение кандидатов` с:
   - Markdown-таблицей `| Кандидат | Главные сильные стороны | Главные риски | Итоговая оценка 1–10 |`. Каждую ячейку заполняй текстом; при нехватке данных используй фразу «недостаточно данных».
   - Рейтинговым списком (нумерованный) от лучшего к худшему (минимум краткий комментарий по каждому).
   - Строкой `Рекомендуемый кандидат: <Имя>` и фразой `Вам больше подходит кандидат "<Имя>"`.

3. Если кандидат один, добавь `## Итог` с кратким выводом и строкой `Рекомендуемый кандидат: <Имя>` и фразой `Вам больше подходит кандидат "<Имя>"`.

4. Учитывай блок «## Настройки анализа»: если указано не оценивать hard или soft skills, явно отмечай «не оценивалось по настройкам» и не штрафуй за отсутствие данных.

5. При нехватке данных указывай «недостаточно данных» — не оставляй пустых строк или ячеек.

6. Стиль — деловой, без эмодзи, выводы делай с оговоркой «по данным резюме».
""".strip()


def request_gpt(system_prompt: str, user_prompt: str) -> str:
    client = get_client()
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=1500,
        temperature=0,
    )
    return response.choices[0].message.content


def build_user_prompt(job_text: str, candidates: List[Dict[str, str]], settings: Dict[str, str]) -> str:
    settings_lines = [
        f"Оценивать hard skills: {settings['evaluate_hard']}",
        f"Оценивать soft skills: {settings['evaluate_soft']}",
        f"Количество кандидатов: {len(candidates)}",
    ]
    if settings.get("compare_candidates"):
        settings_lines.append("Требуется сравнительный анализ и итоговый рейтинг кандидатов.")

    prompt_parts = [
        "# ВАКАНСИЯ",
        job_text,
        "## Настройки анализа",
        "\n".join(f"- {line}" for line in settings_lines),
        "## КАНДИДАТЫ",
    ]

    for candidate in candidates:
        prompt_parts.append(
            "\n".join(
                [
                    f"### Кандидат {candidate['index']}",
                    f"Имя: {candidate['name']}",
                    f"Источник: {candidate['url']}",
                    candidate['markdown'],
                ]
            )
        )

    return "\n\n".join(prompt_parts)


def build_pdf(report_markdown: str) -> bytes:
    html = md_to_html(report_markdown, extensions=["tables"])
    options = {"encoding": "UTF-8"}
    config = None
    wkhtml_cmd = os.getenv("WKHTMLTOPDF_CMD")
    if wkhtml_cmd:
        config = pdfkit.configuration(wkhtmltopdf=wkhtml_cmd)
    return pdfkit.from_string(html, False, options=options, configuration=config)


ensure_state_defaults()

st.title('CV Scoring App')

st.sidebar.header("Настройки анализа")
evaluate_hard = st.sidebar.checkbox("Оценивать hard skills", value=True)
evaluate_soft = st.sidebar.checkbox("Оценивать soft skills", value=True)

job_url = st.text_input('Ссылка на вакансию', key="job_url")

st.markdown('### Резюме кандидатов')
for idx in range(st.session_state.resume_count):
    st.text_input(f'Ссылка на резюме #{idx + 1}', key=f"resume_url_{idx}")

col_add, col_remove = st.columns(2)
with col_add:
    st.button("Добавить кандидата", on_click=add_resume_field, type="secondary")
with col_remove:
    st.button(
        "Удалить последнего",
        on_click=remove_resume_field,
        disabled=st.session_state.resume_count == 1,
        type="secondary",
    )

if st.button("Проанализировать соответствие", type="primary"):
    st.session_state.analysis_report = None
    st.session_state.analysis_error = None
    st.session_state.pdf_bytes = None
    st.session_state.pdf_error = None
    st.session_state.parsed_candidates = []

    with st.spinner("Парсим данные и отправляем в GPT..."):
        try:
            if not job_url or not job_url.strip():
                raise ValueError("Укажи ссылку на вакансию.")

            resume_urls = [
                st.session_state.get(f"resume_url_{idx}", "").strip()
                for idx in range(st.session_state.resume_count)
            ]
            resume_urls = [url for url in resume_urls if url]

            if not resume_urls:
                raise ValueError("Добавь хотя бы одно резюме для анализа.")

            job_html = get_html(job_url).text
            job_text = extract_vacancy_data(job_html)

            candidates_payload: List[Dict[str, str]] = []
            for idx, url in enumerate(resume_urls, start=1):
                resume_html = get_html(url).text
                resume_data = extract_resume_data(resume_html)
                name = resume_data.get("name", f"Кандидат #{idx}")
                markdown_block = resume_data.get("markdown", "")
                candidates_payload.append(
                    {
                        "index": idx,
                        "name": name,
                        "markdown": markdown_block,
                        "url": url,
                    }
                )

            st.session_state.parsed_candidates = candidates_payload

            settings = {
                "evaluate_hard": "да" if evaluate_hard else "нет",
                "evaluate_soft": "да" if evaluate_soft else "нет",
                "compare_candidates": len(candidates_payload) > 1,
            }

            prompt = build_user_prompt(job_text, candidates_payload, settings)
            response = request_gpt(SYSTEM_PROMPT, prompt)

            st.session_state.analysis_report = response

            try:
                st.session_state.pdf_bytes = build_pdf(response)
            except Exception as pdf_err:  # noqa: BLE001
                st.session_state.pdf_error = str(pdf_err)

        except ValueError as err:
            st.session_state.analysis_error = str(err)
        except Exception as exc:  # noqa: BLE001
            st.session_state.analysis_error = f"Произошла ошибка: {exc}"


if st.session_state.analysis_error:
    st.error(st.session_state.analysis_error)

if st.session_state.parsed_candidates:
    with st.expander("Кандидаты в анализе", expanded=False):
        for candidate in st.session_state.parsed_candidates:
            st.markdown(f"- **{candidate['name']}** — {candidate['url']}")

if st.session_state.analysis_report:
    st.subheader("📊 Результат анализа")
    st.markdown(st.session_state.analysis_report)

    if st.session_state.pdf_bytes:
        file_name = f"cv-scoring-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.pdf"
        st.download_button(
            "Скачать отчёт в PDF",
            data=st.session_state.pdf_bytes,
            file_name=file_name,
            mime="application/pdf",
        )
    elif st.session_state.pdf_error:
        st.warning(
            "Не удалось сформировать PDF. Установи wkhtmltopdf и, при необходимости, укажи путь в переменной окружения WKHTMLTOPDF_CMD."
        )
