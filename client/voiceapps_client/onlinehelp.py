"""The online help of an application: its table of contents, and which topic each page opens (Help > This Page).

    HELP = Help("Hello Administration Online Help", (
        Section("System Menu", (Topic("greeting", "Greeting"),)),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

A topic is a template of the application, "help/<id>.html". Its id comes from this list, never from the address: no other
template can be read. A page names its topic: self.page(..., topic="greeting").

In an application that has pages for users, the topics for them are marked: Topic("menus", "Menus", users=True). A user sees
these only; without any, their Help menu has only About.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    users: bool = False  # for users too, not for administrators only


@dataclass(frozen=True)
class Section:
    title: str
    topics: tuple[Topic, ...]


@dataclass(frozen=True)
class Help:
    title: str  # "STM Administration Online Help"
    sections: tuple[Section, ...] = ()

    @property
    def topics(self) -> dict[str, Topic]:
        return {topic.id: topic for section in self.sections for topic in section.topics}

    def for_users(self) -> Help:
        """What a user sees of it."""
        kept = (replace(s, topics=tuple(t for t in s.topics if t.users)) for s in self.sections)
        return replace(self, sections=tuple(s for s in kept if s.topics))
