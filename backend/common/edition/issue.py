"""Editorial content in reading order, independent of pagination and printing."""

from typing import Literal, Self

from pydantic import ConfigDict, Field, HttpUrl, StrictInt, field_validator, model_validator

from .blocks import Block, Chart, Share
from .types import Content, Day, Instant, Key, Number, Text


class Period(Content):
    """Half-open selection interval [start, end) in instants with UTC offsets."""

    start: Instant
    end: Instant

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.start >= self.end:
            raise ValueError("period.end must be later than period.start")
        return self


class Source(Content):
    publisher: Text
    title: Text
    author: Text | None = None
    published_on: Day | None = None
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def public_link(cls, url: HttpUrl) -> HttpUrl:
        if url.username is not None or url.password is not None:
            raise ValueError("a source URL cannot contain credentials")
        return url


class Point(Content):
    id: Key
    label: Text
    value: Number


class Dataset(Content):
    source_id: Key
    unit: Text
    points: list[Point] = Field(min_length=1)

    def point(self, point_id: str) -> Point:
        for point in self.points:
            if point.id == point_id:
                return point
        raise ValueError(f"unknown data point {point_id}")

    @model_validator(mode="after")
    def check_points(self) -> Self:
        if len({point.id for point in self.points}) != len(self.points):
            raise ValueError("point IDs must be unique within a dataset")
        return self


class Story(Content):
    role: Literal["lead", "article", "brief"]
    origin: Literal["news", "note", "collection"] = "news"
    headline: Text
    topic: Text | None = None
    location: Text | None = None
    deck: Text | None = None
    source_ids: list[Key] = Field(
        default_factory=list, description="The first source is the QR target. Notes may omit it."
    )
    blocks: list[Block] = Field(min_length=1)

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        if not self.source_ids and self.origin != "note":
            raise ValueError("news and collections require a source")
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("a story cannot cite the same source ID twice")
        return self


class Section(Content):
    title: Text
    subtitle: Text | None = None
    intro: Text | None = None
    story_ids: list[Key] = Field(min_length=1)


class Issue(Content):
    model_config = ConfigDict(
        json_schema_extra={"$schema": "https://json-schema.org/draft/2020-12/schema"}
    )

    schema_version: Literal["1.0"]
    number: StrictInt = Field(gt=0)
    date: Day
    format: Literal["digest", "weekly", "analysis"]
    language: Literal["ru"]
    period: Period
    sections: list[Section] = Field(min_length=1)
    stories: dict[Key, Story] = Field(min_length=1)
    datasets: dict[Key, Dataset] = Field(default_factory=dict)
    sources: dict[Key, Source] = Field(default_factory=dict)

    def primary_source(self, story_id: str) -> Source | None:
        ids = self.stories[story_id].source_ids
        return self.sources[ids[0]] if ids else None

    @model_validator(mode="after")
    def check_reading_order(self) -> Self:
        seen: set[str] = set()
        for section in self.sections:
            for key in section.story_ids:
                if key not in self.stories:
                    raise ValueError(f"unknown story in sections: {key}")
                if key in seen:
                    raise ValueError(f"story appears twice in sections: {key}")
                seen.add(key)
        if missing := self.stories.keys() - seen:
            raise ValueError(f"stories missing from sections: {sorted(missing)}")
        if sum(story.role == "lead" for story in self.stories.values()) != 1:
            raise ValueError("each issue needs exactly one lead story")
        return self

    @model_validator(mode="after")
    def check_references(self) -> Self:
        for key, data in self.datasets.items():
            if data.source_id not in self.sources:
                raise ValueError(f"datasets.{key}: unknown source {data.source_id}")
        for key, story in self.stories.items():
            if unknown := set(story.source_ids) - self.sources.keys():
                raise ValueError(f"stories.{key}: unknown sources {sorted(unknown)}")
            for index, block in enumerate(story.blocks):
                if not isinstance(block, Chart | Share):
                    continue
                where = f"stories.{key}.blocks.{index}"
                dataset = self.datasets.get(block.dataset_id)
                if dataset is None:
                    raise ValueError(f"{where}: unknown dataset {block.dataset_id}")
                if dataset.source_id not in story.source_ids:
                    raise ValueError(f"{where}: story must cite {dataset.source_id}")
                if isinstance(block, Share):
                    if dataset.unit != "%":
                        raise ValueError(f"{where}: a share requires a percentage dataset")
                    if any(not 0 <= point.value <= 100 for point in dataset.points):
                        raise ValueError(f"{where}: shares must be between 0 and 100")
                    dataset.point(block.point_id)
        return self
