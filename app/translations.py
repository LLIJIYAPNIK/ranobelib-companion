"""Title-wide translation summaries for pre-download selection and needs_translation prompts.

Pure web-layer aggregation over the chapters/branches the SDK already returned from
``get_table_of_contents()`` or ``MultipleTitleTranslationsError.chapters`` — no extra SDK
calls, no chapter parsing or sorting (CLAUDE.md Golden Rule).

TODO(https://github.com/LLIJIYAPNIK/libsocial-sdk/issues/136): ``TitleClient.download_title()``
currently accepts only a single ``branch_id`` (or positional ``translation_index``). Once the
SDK supports a prioritized ``branch_ids`` list (and ``branch_id`` on ``get_volume()`` /
``get_chapters()``), partial translations can be combined with a fallback instead of only
offering branches that cover 100% of ambiguous chapters.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TranslationOption:
    """One translation branch (team / uploader) present in a title's ambiguous chapters."""

    branch_id: int
    label: str
    ambiguous_chapters: int
    total_ambiguous: int
    total_chapters: int
    covers_all: bool


@dataclass(frozen=True)
class TranslationIndexVariant:
    """Positional fallback («Вариант N» -> SDK ``translation_index``) used when no single
    ``branch_id`` covers every ambiguous chapter (or branches lack integer ``branch_id``s)."""

    index: int
    who: str
    chapters: int


@dataclass(frozen=True)
class TitleTranslationsSummary:
    """Everything the UI needs to offer a translation choice before or during a download."""

    ambiguous_count: int
    options: list[TranslationOption]
    complete_options: list[TranslationOption]
    fallback_variants: list[TranslationIndexVariant]

    @property
    def has_complete(self) -> bool:
        return bool(self.complete_options)

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "ambiguous_count": self.ambiguous_count,
            "has_complete": self.has_complete,
            "options": [
                {
                    "branch_id": opt.branch_id,
                    "label": opt.label,
                    "ambiguous_chapters": opt.ambiguous_chapters,
                    "total_ambiguous": opt.total_ambiguous,
                    "total_chapters": opt.total_chapters,
                    "covers_all": opt.covers_all,
                }
                for opt in self.options
            ],
            "fallback_variants": [
                {
                    "index": variant.index,
                    "who": variant.who,
                    "chapters": variant.chapters,
                }
                for variant in self.fallback_variants
            ],
        }


def branch_label(branch: Any) -> str:
    """Human-readable label for a ``ChapterBranch`` (team names, else uploader username)."""
    teams = [
        team.name for team in (getattr(branch, "teams", None) or []) if getattr(team, "name", "")
    ]
    if teams:
        return ", ".join(teams)
    user = getattr(branch, "user", None)
    username = getattr(user, "username", "") or ""
    if username:
        return username
    branch_id = getattr(branch, "branch_id", None)
    return f"Перевод #{branch_id}" if isinstance(branch_id, int) else "Перевод"


def _chapter_branches(chapter: Any, *, open_only: bool) -> list[Any]:
    branches = list(getattr(chapter, "branches", None) or [])
    if open_only:
        branches = [b for b in branches if getattr(b, "is_open", True)]
    return branches


def _build_fallback_variants(
    ambiguous_branch_lists: Sequence[Sequence[Any]],
) -> list[TranslationIndexVariant]:
    width = max((len(branches) for branches in ambiguous_branch_lists), default=0)
    variants: list[TranslationIndexVariant] = []
    for index in range(width):
        names = Counter(
            branch_label(branches[index])
            for branches in ambiguous_branch_lists
            if len(branches) > index
        )
        who = names.most_common(1)[0][0] if names else ""
        variants.append(TranslationIndexVariant(index=index, who=who, chapters=sum(names.values())))
    return variants


def _summarize_branch_lists(
    all_branch_lists: Sequence[Sequence[Any]],
    ambiguous_branch_lists: Sequence[Sequence[Any]],
) -> TitleTranslationsSummary:
    total_ambiguous = len(ambiguous_branch_lists)
    if total_ambiguous == 0:
        return TitleTranslationsSummary(
            ambiguous_count=0,
            options=[],
            complete_options=[],
            fallback_variants=[],
        )

    ambiguous_counts: Counter[int] = Counter()
    total_counts: Counter[int] = Counter()
    labels_by_branch: dict[int, Counter[str]] = {}

    for branches in all_branch_lists:
        seen_in_chapter: set[int] = set()
        for branch in branches:
            bid = getattr(branch, "branch_id", None)
            if not isinstance(bid, int) or isinstance(bid, bool):
                continue
            if bid in seen_in_chapter:
                continue
            seen_in_chapter.add(bid)
            total_counts[bid] += 1
            labels_by_branch.setdefault(bid, Counter())[branch_label(branch)] += 1

    for branches in ambiguous_branch_lists:
        seen_in_chapter = set()
        for branch in branches:
            bid = getattr(branch, "branch_id", None)
            if not isinstance(bid, int) or isinstance(bid, bool):
                continue
            if bid in seen_in_chapter:
                continue
            seen_in_chapter.add(bid)
            ambiguous_counts[bid] += 1
            labels_by_branch.setdefault(bid, Counter())[branch_label(branch)] += 1

    options: list[TranslationOption] = []
    for bid, amb_count in ambiguous_counts.items():
        label_counts = labels_by_branch.get(bid)
        label = label_counts.most_common(1)[0][0] if label_counts else f"Перевод #{bid}"
        tot_count = max(total_counts.get(bid, 0), amb_count)
        options.append(
            TranslationOption(
                branch_id=bid,
                label=label,
                ambiguous_chapters=amb_count,
                total_ambiguous=total_ambiguous,
                total_chapters=tot_count,
                covers_all=amb_count == total_ambiguous,
            )
        )

    options.sort(
        key=lambda opt: (
            not opt.covers_all,
            -opt.ambiguous_chapters,
            -opt.total_chapters,
            opt.label.lower(),
            opt.branch_id,
        )
    )
    complete_options = [opt for opt in options if opt.covers_all]
    fallback_variants = _build_fallback_variants(ambiguous_branch_lists)

    return TitleTranslationsSummary(
        ambiguous_count=total_ambiguous,
        options=options,
        complete_options=complete_options,
        fallback_variants=fallback_variants,
    )


def summarize_title_translations(
    volumes: Sequence[Any], *, open_only: bool = False
) -> TitleTranslationsSummary:
    """Summarize translations across a title's volumes from ``get_table_of_contents()``."""
    all_branch_lists: list[list[Any]] = []
    ambiguous_branch_lists: list[list[Any]] = []
    for volume in volumes:
        for chapter in getattr(volume, "chapters", None) or []:
            branches = _chapter_branches(chapter, open_only=open_only)
            all_branch_lists.append(branches)
            if len(branches) > 1:
                ambiguous_branch_lists.append(branches)
    return _summarize_branch_lists(all_branch_lists, ambiguous_branch_lists)


def summarize_ambiguous_chapters(
    ambiguous_chapters: Sequence[Any],
) -> TitleTranslationsSummary:
    """Summarize translations across ``MultipleTitleTranslationsError.chapters``."""
    branch_lists = [_chapter_branches(ch, open_only=False) for ch in ambiguous_chapters]
    return _summarize_branch_lists(branch_lists, branch_lists)
