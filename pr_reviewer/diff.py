import re
from dataclasses import dataclass, field

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class FileDiff:
    path: str
    right_lines: dict[int, int] = field(default_factory=dict)

    def has_line(self, line: int) -> bool:
        return line in self.right_lines

    def same_hunk(self, start_line: int, line: int) -> bool:
        return (
            start_line < line
            and self.has_line(start_line)
            and self.has_line(line)
            and self.right_lines[start_line] == self.right_lines[line]
            and all(self.has_line(number) for number in range(start_line, line + 1))
        )


def parse_patch(path: str, patch: str | None) -> FileDiff:
    file_diff = FileDiff(path)
    if not patch:
        return file_diff

    hunk_index = -1
    right_line = 0
    for raw_line in patch.splitlines():
        header = HUNK_HEADER.match(raw_line)
        if header:
            hunk_index += 1
            right_line = int(header.group(1))
            continue
        if hunk_index < 0 or raw_line.startswith("\\"):
            continue
        if raw_line.startswith("-"):
            continue
        file_diff.right_lines[right_line] = hunk_index
        right_line += 1
    return file_diff


def parse_pull_files(files: list[dict]) -> dict[str, FileDiff]:
    return {
        item["filename"]: parse_patch(item["filename"], item.get("patch"))
        for item in files
        if item.get("status") != "removed"
    }
