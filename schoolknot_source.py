"""Parse complete, authenticated SchoolKnot Due Reports without changing records."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
class SchoolKnotAuthRequired(RuntimeError):
    pass


class IncompleteReport(RuntimeError):
    pass


@dataclass
class DueSnapshot:
    branch_id: str
    academic_year: str
    captured_at: str
    students: list[dict]
    displayed_student_count: int
    displayed_total_due: Decimal
    extracted_total_due: Decimal
    reconciled_component_count: int
    source_url: str


def _money(value: str) -> Decimal:
    raw = str(value or "").strip().replace("\u2212", "-")
    zero_mark = re.sub(r"[\s,\u20b9]", "", raw)
    if not raw or zero_mark in {"-", "\u2014", "\u2013"}:
        return Decimal("0.00")
    cleaned = re.sub(r"[^0-9.\-]", "", raw.replace(",", ""))
    if not cleaned:
        raise IncompleteReport(f"Unexpected amount in SchoolKnot report: {value!r}")
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise IncompleteReport(f"Unexpected amount in SchoolKnot report: {value!r}") from exc


def _schedule_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def school_group_for_class_name(value: str) -> str:
    """Map SchoolKnot class labels to the stable Edunidhi identity group."""
    text = re.sub(r"\s+", " ", str(value or "")).strip().upper()
    if not text:
        return ""
    if "EUROKIDS" in text:
        return "EUROKIDS"
    if "CBSE" in text or re.search(r"\b(SCHOLARS|ACHIEVERS|PIONEERS?)\b", text):
        return "CBSE 1-10"
    if "KAKATIYA" in text:
        return "Kakatiya School"
    if "SRI GAYATRI" in text:
        return "Sri Gayatri School"
    # Same rule as feeGroup_ in the Edunidhi backend: JOSHI'S PLAYGROUP and unlabelled KG classes are SSC KG.
    if re.match(r"JOSHIS?\b", text) or text.startswith(("NURSERY ", "LKG ", "UKG ")):
        return "SSC KG"
    if "SSC" in text and re.search(r"\b(NURSERY|LKG|UKG|KG)\b", text):
        return "SSC KG"
    grade = re.search(r"(?<!\d)(10|[1-9])(?!\d)", text)
    if "SSC" in text and grade:
        return "SSC 1-5" if int(grade.group(1)) <= 5 else "SSC 6-10"
    return ""


def _schedule_due_date(term_schedule: dict | None, fee_head: str, term_name: str) -> str:
    if not term_schedule:
        return ""
    key = _schedule_key(term_name)
    by_head = {}
    records_by_head = {}
    for record in term_schedule.get("records", []):
        if not isinstance(record, dict):
            continue
        head_key = _schedule_key(record.get("fee_head", ""))
        due_date = str(record.get("due_date", ""))
        by_head.setdefault(head_key, {})[_schedule_key(record.get("term_name", ""))] = due_date
        records_by_head.setdefault(head_key, []).append(due_date)
    candidates = [_schedule_key(fee_head)]
    base_head = re.sub(r"[- ]*late\s*fee\s*$", "", fee_head, flags=re.I).strip()
    if base_head != fee_head:
        candidates.append(_schedule_key(base_head))
    for head_key in candidates:
        value = by_head.get(head_key, {}).get(key, "") if key else ""
        if value:
            return value
        unique_dates = {item for item in records_by_head.get(head_key, []) if item}
        if len(unique_dates) == 1:
            return next(iter(unique_dates))
    return ""


def parse_due_report(page, branch_id: str, term_schedule: dict | None = None) -> DueSnapshot:
    """Parse the complete rendered report, including its displayed total row."""
    for table in page.locator("table").all():
        try:
            raw = table.evaluate("""(t) => {
              if (!t.tHead || t.tHead.rows.length < 2 || !t.tBodies.length) return null;
              const datePattern = /(?:\\b\\d{4}-\\d{1,2}-\\d{1,2}\\b|\\b\\d{1,2}[\\/-]\\d{1,2}[\\/-]\\d{2,4}\\b|\\b\\d{1,2}\\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+\\d{4}\\b|\\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+\\d{1,2},?\\s+\\d{4}\\b)/i;
              const dueDate = c => {
                const values = [c.getAttribute('title'), c.getAttribute('aria-label'), ...Array.from(c.attributes).filter(a => /due.?date|installment.?date|term.?date/i.test(a.name)).map(a => a.value)];
                for (const value of values) { const match = String(value || '').match(datePattern); if (match) return match[0]; }
                return '';
              };
              const top = Array.from(t.tHead.rows[0].cells).map(c => ({name:c.innerText.trim(), colspan:c.colSpan, rowspan:c.rowSpan, due_date:dueDate(c)}));
              if (!top.some(c => c.name.toLowerCase() === 'total due')) return null;
              const sub = Array.from(t.tHead.rows[1].cells).map(c => ({name:c.innerText.trim(), due_date:dueDate(c)}));
              const bodyRows = Array.from(t.tBodies[0].rows);
              const rows = bodyRows.map(r => Array.from(r.cells).map(c => c.innerText.trim()));
              const rowDueDates = bodyRows.map(r => Array.from(r.cells).map(dueDate));
              return {top, sub, rows, rowDueDates};
            }""")
        except Exception:
            continue
        if not raw:
            continue

        columns: list[dict] = []
        sub_index = 0
        for heading in raw["top"]:
            if heading["rowspan"] > 1:
                columns.append({"name": heading["name"], "component": None, "due_date": heading.get("due_date", "")})
            else:
                for component in raw["sub"][sub_index:sub_index + heading["colspan"]]:
                    columns.append({"name": heading["name"], "component": component["name"], "due_date": component.get("due_date") or heading.get("due_date", "")})
                sub_index += heading["colspan"]
        if len(columns) < 7:
            raise IncompleteReport("SchoolKnot Due Report header is incomplete")
        total_index = next((i for i, col in enumerate(columns) if col["name"].strip().lower() == "total due"), None)
        if total_index is None:
            raise IncompleteReport("SchoolKnot Due Report has no Total Due column")

        total_row = None
        data_rows = []
        for raw_row_index, cells in enumerate(raw["rows"]):
            if cells[0].strip().lower() in {"total", "grand total"}:
                total_row = cells
            elif cells[0].strip():
                if len(cells) != len(columns):
                    raise IncompleteReport("SchoolKnot Due Report contains a partial student row")
                data_rows.append((raw_row_index, cells))
        if total_row is None:
            raise IncompleteReport("SchoolKnot Due Report total row is missing")
        if not data_rows:
            raise IncompleteReport("SchoolKnot Due Report returned no student rows")

        academic_year = page.locator("select[name='academic_year'] option:checked").inner_text().strip()
        if not academic_year:
            raise IncompleteReport("SchoolKnot did not show a selected academic year")
        students = []
        seen_identities: set[tuple[str, str]] = set()
        for row_index, cells in data_rows:
            name, admission, roll, klass, admission_date = (cells + [""] * 5)[:5]
            admission_key = admission.strip().casefold()
            if not admission_key:
                raise IncompleteReport("A student row has no admission number")
            group = school_group_for_class_name(klass)
            if not group:
                raise IncompleteReport("A student row has a class label that cannot be mapped to an Edunidhi group")
            identity = (group.casefold(), re.sub(r"\s+", "", admission_key))
            if identity in seen_identities:
                raise IncompleteReport("Duplicate school group and admission identity in SchoolKnot Due Report")
            seen_identities.add(identity)
            due_components = []
            component_sum = Decimal("0.00")
            for i in range(5, total_index):
                amount = _money(cells[i])
                component_sum += amount
                due_components.append({
                    "source_column": i,
                    "fee_head": columns[i]["name"],
                    "installment": columns[i]["component"] or "",
                    "due_date": columns[i].get("due_date") or (raw.get("rowDueDates", [])[row_index][i] if row_index < len(raw.get("rowDueDates", [])) and i < len(raw.get("rowDueDates", [])[row_index]) else "") or _schedule_due_date(term_schedule, columns[i]["name"], columns[i]["component"] or ""),
                    "due_amount": amount,
                })
            total_due = _money(cells[total_index])
            if component_sum != total_due:
                raise IncompleteReport(
                    f"Fee-component sum does not match Total Due for admission number {admission}"
                )
            students.append({
                "branch_id": branch_id,
                "academic_year": academic_year,
                "student_id": "",
                "admission_number": admission.strip(),
                "student_name": name.strip(),
                "roll_number": roll.strip(),
                "class": klass.strip(),
                "admission_date": admission_date.strip(),
                "fee_components": due_components,
                "total_due": total_due,
            })

        # SchoolKnot's aggregate row omits trailing cells used only for preview
        # controls (and can omit fee-head totals with no values). Its final
        # populated cell is the displayed Total Due, while student rows retain
        # the complete fee-head/installment grid.
        total_cells = [cell for cell in total_row if cell.strip()]
        if not total_cells:
            raise IncompleteReport("SchoolKnot Due Report total row is empty")
        displayed_total = _money(total_cells[-1])
        extracted_total = sum((s["total_due"] for s in students), Decimal("0.00"))
        if displayed_total != extracted_total:
            raise IncompleteReport("Extracted student total does not match SchoolKnot's displayed Total Due")
        source_url = page.url.split("?", 1)[0].split("#", 1)[0]
        return DueSnapshot(
            branch_id=branch_id,
            academic_year=academic_year,
            captured_at="",
            students=students,
            displayed_student_count=len(data_rows),
            displayed_total_due=displayed_total,
            extracted_total_due=extracted_total,
            reconciled_component_count=sum(len(s["fee_components"]) for s in students),
            source_url=source_url,
        )
    raise IncompleteReport("Could not find the complete SchoolKnot Due Report table")
