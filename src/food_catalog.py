"""Read category metadata from the historical food catalog report."""


def documented_categories(path):
    categories = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split("|")
        if len(fields) >= 6 and fields[1].strip().isdigit():
            categories[fields[2].strip()] = fields[3].strip()
    return categories
