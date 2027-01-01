# Long skills: their table of contents, and one section of them. A part of NOIR: noir.py says how the parts belong together.
# The same rules are in SkillSections.kt of the app, and both are tested with the same text.

SKILL_WHOLE = 8 * 1024          # bytes. A selected skill up to this size is part of every request as a whole, a longer one only with its contents
SKILL_READ_WHOLE = 32 * 1024    # bytes. A longer one is read section by section
_SKILL_CONTENTS_MOST = 60       # headings in one table of contents


def _skill_outline(text):
    """The headings as (level, title, start, end). A section goes to the next heading that is not below it. Code blocks are left out."""
    found, fence, at = [], "", 0
    for line in re.findall(r"[^\n]*\n|[^\n]+", text):
        mark = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence:
            if mark and mark[1].startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            head = re.match(r" {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*\r?\n?$", line)
            if head and head[2]:
                found.append((len(head[1]), head[2], at))
        at += len(line)
    return [(level, title, start, next((s for deep, _, s in found[i + 1:] if deep <= level), len(text)))
            for i, (level, title, start) in enumerate(found)]


def _skill_about(text):
    """One line on what the skill is for: "description" between the two --- at its start, or else its first line."""
    lines = text[:8192].split("\n")
    if lines and lines[0].strip() == "---":
        end = next((i for i, l in enumerate(lines[1:], 1) if l.strip() == "---"), 0)
        for line in lines[1:end]:
            key, _, value = line.partition(":")
            if key.strip() == "description" and value.strip().strip("\"'>|"):
                return value.strip().strip("\"'")[:300]
        lines = lines[end + 1:] if end else lines
    return next((t for t in (l.strip().lstrip("#").strip() for l in lines) if t), "")[:120]


def _skill_line(folder, name, text):
    """The description that the user, the agent or the app gave it, or else one from its text."""
    return " ".join(_mem_meta_read(folder).get(name, "").split()) or _skill_about(text)


def _skill_describe(folder, name, text):
    """Keeps the description of a skill. Empty: it has none any more."""
    with _SKILLS_LOCK:
        known = _mem_meta_read(folder)
        if known.get(name, "") != text:
            known[name] = text
            _mem_meta_write(folder, {k: v for k, v in known.items() if v})


def _skill_contents(text):
    """Its headings as a list. The deepest ones are left out first if there are too many. Empty if there is nothing to choose from."""
    all_ = _skill_outline(text)
    if len(all_) < 2:
        return ""
    for deepest in range(6, 0, -1):
        shown = [h for h in all_ if h[0] <= deepest]
        if len(shown) <= _SKILL_CONTENTS_MOST:
            break
    shown = shown or all_
    top = min(h[0] for h in shown)
    more = len(shown) - _SKILL_CONTENTS_MOST
    return "\n".join("  " * (h[0] - top) + "- " + h[1] for h in shown[:_SKILL_CONTENTS_MOST]) + ("\n- and %d more" % more if more > 0 else "")


def _skill_section(text, want):
    """The section with this heading. The start of the heading is enough, such as its number. An error names the headings."""
    def plain(s):
        return " ".join(s.replace("`", "").replace("*", "").strip().lstrip("#").split()).lower()
    want = plain(want)
    all_ = _skill_outline(text)
    for fits in (lambda t: t == want, lambda t: t.startswith(want) and not t[len(want):len(want) + 1].isalnum(), lambda t: want in t):
        hits = [h for h in all_ if fits(plain(h[1]))]
        if len(hits) == 1:
            return text[hits[0][2]:hits[0][3]].rstrip()
        if hits:
            return "Error: several sections fit: %s" % "; ".join(h[1] for h in hits[:20])
    return "Error: no section like that. " + ("The sections are:\n" + _skill_contents(text) if len(all_) > 1 else "This skill has no sections. Read it without section.")


def _skill_to_read(text, section):
    """What the AI gets when it reads a skill."""
    if section.strip():
        return _skill_section(text, section)
    contents = _skill_contents(text)
    if len(text.encode()) <= SKILL_READ_WHOLE or not contents:
        return text
    all_ = _skill_outline(text)
    first = all_[1][2] if all_[0][0] < all_[1][0] else all_[0][2]
    return "%s\n\n[NOIR: this skill is long, so this is only its beginning. Read what you need with section, one at a time. Its sections:\n%s]" % (
        text[:min(first, 4000)].rstrip(), contents)


def _skill_in_prompt(name, text, can_read, folder):
    """What is in every request. Without the tool to read it, a long one has to be there as a whole."""
    contents = _skill_contents(text)
    if not can_read or len(text.encode()) <= SKILL_WHOLE or not contents:
        return "\n\n=== SKILL FILE: %s ===\n%s" % (name, text)
    return ("\n\n=== SKILL FILE: %s (long, only its contents are here) ===\n%s\nBefore work that it is about, read the sections you need with "
            "read_skill_file, name and section. Do not claim to know what you have not read.\n%s" % (name, _skill_line(folder, name, text), contents))
