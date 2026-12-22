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
        (["Café", "Ñandú", "Über"], "cafe-nandu-uber"),
        (["Їжак", "і", "Євген", "ґанок"], "yizhak-i-yevgen-ganok"),
        (["Ўсё"], "wse"),
        (["серф", "🌊", "x²"], "serf-x2"),
    ],
)
def test_video_id_follows_the_fixed_transliteration_table(
    cli: Cli, words: list[str], video_id: str
) -> None:
    result = cli("new", *words, "--json")

    assert result.json() == {"ok": True, "video_id": video_id, "path": str(cli.video_dir(video_id))}


def test_video_id_refuses_a_letter_it_cannot_transliterate(cli: Cli) -> None:
    result = cli("new", "серф", "海", "海λ", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": "cannot transliterate '海', 'λ'; use Russian or Latin letters and digits",
    }
    assert not (cli.repo / "videos").exists()
