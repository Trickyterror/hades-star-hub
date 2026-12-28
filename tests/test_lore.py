"""The History and Charter pages: posts from their channels, cleaned and grouped into entries."""

from hshub import lore


def test_posts_are_cleaned_and_grouped_into_entries() -> None:
    msgs = [
        {
            "timestamp": "2024-03-23T10:00:00+00:00",
            "content": "On March 9th, 2024, Tricky created the Titans",
        },
        {
            "timestamp": "2024-03-23T10:05:00+00:00",
            "content": "• We won our first White Star <@&123456789012345678>!",
        },
        {"timestamp": "2024-05-09T10:00:00+00:00", "content": "Q, I began my reign <:ws:998877665544332211>"},
        {"timestamp": "2024-05-18T10:00:00+00:00", "content": "Darrow appointed the 5th FO"},
        {
            "timestamp": "2024-05-18T10:10:00+00:00",
            "content": "As my final order I made <@111222333444555666> FO",
        },
        {"timestamp": "2024-05-19T10:00:00+00:00", "content": ""},
    ]
    posts = lore.posts_of("history", msgs)
    assert len(posts) == 5 and "<@" not in str(posts) and ":ws:" in posts[2]["text"]
    es = lore.entries("history", posts)
    assert [(e["title"], len(e["posts"])) for e in es] == [
        ("Darrow appointed the 5th FO", 2),  # "made … FO" alone doesn't start one
        ("Q, I began my reign :ws:", 1),  # weeks later: a new entry
        ("On March 9th, 2024, Tricky created the Titans", 2),
    ]


def test_long_first_lines_and_the_charters_styled_letters() -> None:
    long = "On July 1st, Darrow appointed Tricky as the 6th First Officer. " + "It went on and on. " * 10
    title, whole = lore.title_of(long)
    assert (title, whole) == ("On July 1st, Darrow appointed Tricky as the 6th First Officer", False)
    assert lore.plain("𝖂𝖊 𝖜𝖔𝖗𝖐 𝖆𝖘 𝖆 𝖉𝖊𝖒𝖔𝖈𝖗𝖆𝖈𝖞") == "We work as a democracy"
    assert lore.plain("ᴛʜᴇ ꜰɪʀꜱᴛ ᴏꜰꜰɪᴄᴇʀ ɪꜱ ᴀᴄᴛɪᴠᴇ. ᴛʜᴇʏ ʟᴇᴀᴅ.") == "The first officer is active. They lead."
    assert lore.plain("vıѕıơη ѕтαтємєηт") == "Vision statement"
