"""Content blocks describe meaning. The compositor chooses their appearance."""

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from .types import Content, Key, Number, Text


class Paragraph(Content):
    type: Literal["paragraph"]
    text: Text
    label: Text | None = None


class Heading(Content):
    type: Literal["heading"]
    text: Text


class Share(Content):
    """One percentage and its complement, both derived from the same data point."""

    type: Literal["share"]
    dataset_id: Key
    point_id: Key
    label: Text
    remainder_label: Text
    counted_unit: Text | None = Field(
        default=None, description="What the 100 marks count, phrased after 'из 100'."
    )
    caption: Text


class Chart(Content):
    type: Literal["chart"]
    dataset_id: Key
    title: Text
    subtitle: Text | None = None
    caption: Text | None = None


class Table(Content):
    type: Literal["table"]
    columns: list[Text] = Field(min_length=1)
    rows: list[list[Text | Number]] = Field(min_length=1)
    caption: Text | None = None

    @model_validator(mode="after")
    def check_width(self) -> Self:
        for index, row in enumerate(self.rows):
            if len(row) != len(self.columns):
                raise ValueError(f"row {index} must have one cell per column")
        return self


class Image(Content):
    type: Literal["image"]
    path: str = Field(pattern=r"^(?:[\w-]+/)*[\w-][\w.-]*\.(?:svg|png|jpe?g|webp)$")
    alt: Text
    caption: Text | None = None


class Event(Content):
    label: Text
    text: Text


class Timeline(Content):
    type: Literal["timeline"]
    events: list[Event] = Field(min_length=1)


class Quote(Content):
    type: Literal["quote"]
    text: Text
    attribution: Text


class ListBlock(Content):
    type: Literal["list"]
    items: list[Text] = Field(min_length=1)
    ordered: StrictBool = False


class Code(Content):
    type: Literal["code"]
    language: Text
    text: Text


class Edge(Content):
    start: Key
    end: Key
    label: Text | None = None


class Diagram(Content):
    type: Literal["diagram"]
    nodes: dict[Key, Text] = Field(min_length=1)
    edges: list[Edge] = Field(min_length=1)
    caption: Text | None = None

    @model_validator(mode="after")
    def check_edges(self) -> Self:
        for index, edge in enumerate(self.edges):
            if edge.start not in self.nodes or edge.end not in self.nodes:
                raise ValueError(f"edge {index} refers to an unknown node")
        return self


class Formula(Content):
    type: Literal["formula"]
    expression: Text
    caption: Text | None = None


type Block = Annotated[
    Paragraph
    | Heading
    | Share
    | Chart
    | Table
    | Image
    | Timeline
    | Quote
    | ListBlock
    | Code
    | Diagram
    | Formula,
    Field(discriminator="type"),
]
