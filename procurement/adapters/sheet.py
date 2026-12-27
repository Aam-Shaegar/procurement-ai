import csv
import io
import json
import resource
import sys
import zipfile
from collections import Counter
from datetime import date, datetime
from itertools import islice
from pathlib import PurePosixPath
from xml.etree.ElementTree import ParseError

import openpyxl
from defusedxml.common import DefusedXmlException

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 50025
MAX_COLUMNS = 64
MAX_TEXT = 2048


def as_text(value):
    if isinstance(value, datetime | date):
        return value.strftime("%Y-%m-%d")
    text = "" if value is None else str(value)
    if len(text) > MAX_TEXT or "\x00" in text:
        raise ValueError("Недопустимая длина или символ в ячейке")
    return text


def collect(rows, preview):
    result: list[list[str]] = []
    length = 0
    for row in islice(rows, 28 if preview else MAX_ROWS + 1):
        if len(row) > MAX_COLUMNS or len(result) == MAX_ROWS:
            raise ValueError("Превышено ограничение строк или столбцов")
        values = [as_text(value) for value in row]
        length += sum(map(len, values))
        if length > MAX_BYTES * 2:
            raise ValueError("Слишком много текста в листе")
        result.append(values)
    return result


def csv_delimiter(text: str) -> str:
    sample = text[:131072]

    def score(delimiter: str) -> tuple[int, int, int]:
        reader = csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter, strict=True)
        widths: Counter[int] = Counter()
        try:
            for row in islice(reader, 48):
                if 1 < len(row) <= MAX_COLUMNS:
                    widths[len(row)] += 1
        except csv.Error:
            if len(sample) == len(text):
                return (0, 0, 0)
        return max(
            ((count, sum(widths.values()), width) for width, count in widths.items()),
            default=(0, 0, 0),
        )

    return max((";", ",", "\t"), key=score)


def read(data, ext, sheet):
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Пустой или слишком большой файл")
    if ext == ".csv":
        if data.startswith(b"PK") or b"\0" in data:
            raise ValueError("Ожидался текст CSV")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
        delimiter = csv_delimiter(text)
        return {
            "CSV": collect(
                csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True), not sheet
            )
        }
    if ext != ".xlsx":
        raise ValueError("Допустимы CSV и XLSX")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 1024 or sum(f.file_size for f in members) > 96 * 1024 * 1024:
            raise ValueError("Слишком большой архив")
        for entry in members:
            name = entry.filename.lower()
            if (
                "vbaproject" in name
                or "externallinks" in name
                or ".." in PurePosixPath(name).parts
                or entry.flag_bits & 1
            ):
                raise ValueError("Макросы, внешние связи и шифрование запрещены")
            if name.endswith(".rels") and b'targetmode="external"' in archive.read(entry).lower():
                raise ValueError("Внешние ссылки запрещены")
    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) > 20:
            raise ValueError("Слишком много листов")
        result = {}
        for page in book.worksheets:
            if sheet and page.title != sheet:
                continue
            if (page.max_column or 0) > MAX_COLUMNS or (page.max_row or 0) > MAX_ROWS:
                raise ValueError("Лист выходит за пределы шаблона")
            page.reset_dimensions()
            result[page.title] = collect(page.values, not sheet)
        return result
    finally:
        book.close()


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    csv.field_size_limit(MAX_TEXT)
    try:
        sheets = read(sys.stdin.buffer.read(MAX_BYTES + 1), sys.argv[1], sys.argv[2])
        print(json.dumps({"sheets": sheets}, ensure_ascii=False))
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        csv.Error,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        ParseError,
        DefusedXmlException,
        openpyxl.utils.exceptions.InvalidFileException,
    ):
        print(
            json.dumps(
                {"error": "Файл повреждён, содержит запрещённые элементы или превышает лимит формата"}
            )
        )
