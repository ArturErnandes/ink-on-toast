from layout.scoring import Row, best_pages


def test_a_small_change_in_padding_can_save_a_page() -> None:
    options = [
        [Row(1, "normal", 558, 0), Row(1, "compact", 535, 2)],
        [Row(2, "briefs", 176, 0)],
    ]
    pages = best_pages(options, 724)
    assert [[r.html for r in page] for page in pages] == [["compact", "briefs"]]


def test_short_notes_can_move_to_the_following_page_in_order() -> None:
    options = [
        [Row(1, "lead", 550, 0)],
        [Row(2, "A", 140, 0), Row(3, "AB", 210, 0)],
        [Row(3, "B", 140, 0)],
        [Row(4, "article", 535, 0)],
    ]
    pages = best_pages(options, 724)
    assert [[r.html for r in page] for page in pages] == [["lead", "A"], ["B", "article"]]
