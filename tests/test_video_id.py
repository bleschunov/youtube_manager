from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from conftest import Cli


@pytest.mark.parametrize(
    ("words", "video_id"),
    [
        (["Первый", "серф"], "pervyy-serf"),
        (["абвгдеёжзий"], "abvgdeezhziy"),
        (["клмнопрстуф"], "klmnoprstuf"),
        (["хцчшщъыьэюя"], "khtschshshchyeyuya"),
        (["Съёмка", "подъезда"], "semka-podezda"),
        (["Серф", "2024", "GoPro"], "serf-2024-gopro"),
        (["волна,", "—  ветер!"], "volna-veter"),
        (["пляж-утро"], "plyazh-utro"),
    ],
)
def test_video_id_follows_the_fixed_transliteration_table(
    cli: Cli, words: list[str], video_id: str
) -> None:
    result = cli("new", *words, "--json")

    assert result.json() == {"ok": True, "video_id": video_id, "path": str(cli.video_dir(video_id))}
