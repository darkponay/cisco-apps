"""The online help of an application: its table of contents, and which topic each page opens (Help > This Page).

    HELP = Help("Cisco Hello Administration Online Help", (
        Section("System Menu", (Topic("greeting", "Greeting"),)),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

A topic is a template of the application, "help/<id>.html". Its id comes from this list, never from the address: no other
template can be read. A page names its topic: self.page(..., topic="greeting").
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    id: str
    title: str


@dataclass(frozen=True)
class Section:
    title: str
    topics: tuple[Topic, ...]


@dataclass(frozen=True)
class Help:
    title: str  # "Cisco STM Administration Online Help"
    sections: tuple[Section, ...] = ()

    @property
    def topics(self) -> dict[str, Topic]:
        return {topic.id: topic for section in self.sections for topic in section.topics}
