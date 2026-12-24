"""Classification and change tracking for School Fee SSC installments 1–6."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


INSTALLMENT_FIELDS = tuple(f"Installment {number}" for number in range(1, 7))


def amount(value) -> Decimal:
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    try:
        return Decimal(str(value or "0").replace(",", "").strip()).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid SchoolKnot outstanding amount: {value!r}") from exc


def classify_student(student: dict) -> int | None:
    """Return the earliest installment with a positive balance, or None if cleared."""
    for category, field in enumerate(INSTALLMENT_FIELDS, start=1):
        if amount(student.get(field, 0)) > 0:
            return category
    return None


def categorize_students(students: list[dict]) -> dict[int, list[dict]]:
    """Place each student with a positive balance in exactly one category."""
    categories = {number: [] for number in range(1, 7)}
    seen = set()
    for student in students:
        admission = str(student.get("Admission Number", student.get("admission_number", ""))).strip()
        if not admission:
            raise ValueError("A SchoolKnot student record has no admission number")
        key = admission.casefold()
        if key in seen:
            raise ValueError(f"Duplicate admission number in SchoolKnot data: {admission}")
        seen.add(key)
        category = classify_student(student)
        if category is not None:
            categories[category].append(student)
    return categories


def due_by_admission(students: list[dict]) -> dict[str, dict]:
    result = {}
    for student in students:
        admission = str(student.get("Admission Number", student.get("admission_number", ""))).strip()
        if not admission:
            raise ValueError("A SchoolKnot student record has no admission number")
        key = admission.casefold()
        if key in result:
            raise ValueError(f"Duplicate admission number in SchoolKnot data: {admission}")
        result[key] = student
    return result


def changed_installments(previous: list[dict], current: list[dict], captured_at: str,
                         snapshot_id: str) -> list[dict]:
    """Emit history only for changed amounts, including clearances and corrections."""
    old_by_admission = due_by_admission(previous)
    new_by_admission = due_by_admission(current)
    events = []
    for admission in sorted(set(old_by_admission) | set(new_by_admission)):
        old = old_by_admission.get(admission, {})
        new = new_by_admission.get(admission, {})
        base = new or old
        for number, field in enumerate(INSTALLMENT_FIELDS, start=1):
            old_value = amount(old.get(field, 0))
            new_value = amount(new.get(field, 0))
            if old_value == new_value:
                continue
            events.append({
                "snapshot_id": snapshot_id,
                "captured_at": captured_at,
                "admission_number": str(base.get("Admission Number", base.get("admission_number", ""))).strip(),
                "student_name": base.get("Student Name", base.get("student_name", "")),
                "class": base.get("Class", base.get("class", "")),
                "section": base.get("Section", base.get("section", "")),
                "installment": number,
                "previous_due": old_value,
                "current_due": new_value,
                "delta": new_value - old_value,
            })
    return events
