"""
Skill loader — reads backend/ai_skills/ SKILL.md files and injects them into backend prompts.

backend/ai_skills/ holds the *product* domain-knowledge skills read when a mémoire is written. The
analysis reads none: its whole instruction is in services/ai/prompts.py. They were relocated here from .claude/skills/ (which is gitignored
and therefore not deployed) so the enrichment actually ships with the backend.
"""

import pathlib
import functools

# Tracked, deployed product skills. Resolved relative to this module (cwd-independent):
# parents[1] == backend/ → backend/ai_skills.
_SKILLS_ROOT = pathlib.Path(__file__).resolve().parents[1] / "ai_skills"


@functools.lru_cache(maxsize=32)
def load_skill(skill_name: str) -> str:
    """Load a skill's SKILL.md content, stripping YAML frontmatter.

    Returns the markdown body (everything after the closing '---'),
    or empty string if skill not found.
    """
    skill_path = _SKILLS_ROOT / skill_name / "SKILL.md"
    if not skill_path.is_file():
        return ""

    text = skill_path.read_text(encoding="utf-8")

    # Strip YAML frontmatter (--- ... ---)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            text = text[end + 3:].lstrip("\n")

    return text


@functools.lru_cache(maxsize=32)
def load_skill_reference(skill_name: str, ref_filename: str) -> str:
    """Load a reference file from a skill's references/ directory.

    Returns file content or empty string if not found.
    """
    ref_path = _SKILLS_ROOT / skill_name / "references" / ref_filename
    if not ref_path.is_file():
        return ""
    return ref_path.read_text(encoding="utf-8")
