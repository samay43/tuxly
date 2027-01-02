"""The file with the saved chats."""

import random
import sqlite3
from contextlib import closing

import pytest

from tuxly_brain import chat_store
from tuxly_brain.chat_store import MIGRATIONS, ChatDeletedError, ChatStore, HistoryError


@pytest.fixture
def store():
    return ChatStore()


def save(store, chat, question="q", *events, last_turn=None):
    turn, others = store.start_turn(chat, question[:80], question, last_turn, 100)
    for event in events:
        store.add_event(turn, event)
    return turn, others


def text(content):
    return {"type": "text", "text": content}


def files(folder):
    return sorted(path.name for path in folder.iterdir())


def test_chats_are_saved_and_loaded(store):
    first, _ = save(store, "a", "one", text("1"), text("2"))
    save(store, "b", "other")
    second, others = save(store, "a", "two", last_turn=first)
    assert others == []
    # A new one reads the file again, like after a restart.
    store = ChatStore()
    assert [(chat["id"], chat["title"]) for chat in store.list_chats()] == [
        ("a", "one"),
        ("b", "other"),
    ]
    chat = store.load_chat("a")
    assert [turn.id for turn in chat.turns] == [first, second]
    assert [turn.question for turn in chat.turns] == ["one", "two"]
    assert chat.turns[0].events == [text("1"), text("2")]
    assert store.load_chat("unknown") is None


def test_turns_that_the_caller_does_not_know_are_returned(store):
    known, _ = save(store, "a", "one")
    save(store, "a", "two", text("x"), last_turn=known)
    save(store, "a", "three", last_turn=known)
    _, others = save(store, "a", "four", last_turn=known)
    assert [turn.question for turn in others] == ["two", "three"]
    assert others[0].events == [text("x")]
    _, others = store.start_turn("a", "", "five", None, 2)
    assert [turn.question for turn in others] == ["three", "four"]


def test_only_the_user_can_read_the_files(store, memory_folder):
    memory_folder.mkdir(parents=True, mode=0o755)
    (memory_folder / "chats.db").touch(0o644)
    save(store, "a")
    assert store.path == memory_folder / "chats.db"
    assert files(memory_folder) == ["chats.db"]
    assert memory_folder.stat().st_mode & 0o777 == 0o700

    # In the middle of a change there is a second file.
    modes = {}

    def look(_):
        for path in memory_folder.iterdir():
            modes[path.name] = path.stat().st_mode & 0o777
        return "x"

    with store._open() as database:
        database.create_function("look", 1, look)
        with chat_store._transaction(database):
            database.execute("INSERT INTO chats VALUES ('b', 'x', 'x')")
            database.execute("SELECT look(1)").fetchone()
    assert modes == {"chats.db": 0o600, "chats.db-journal": 0o600}


# With the first three, `secure_delete` alone leaves text of a deleted chat in the file.
@pytest.mark.parametrize("seed", [0, 20, 24, 1, 2])
def test_a_deleted_chat_is_gone_from_the_file(store, memory_folder, seed):
    """With many sizes, because SQLite leaves parts of old rows behind when it moves them."""
    pick = random.Random(seed)
    kept, deleted = [], []
    for number in range(60):
        mark = f"mark{number}x"
        kept.append(mark)
        events = [text(mark * pick.choice([1, 5, 50, 900])) for _ in range(pick.randint(0, 5))]
        save(store, mark, mark * pick.choice([1, 9, 900]), *events)
        if pick.random() < 0.4:
            deleted.append(kept.pop(pick.randrange(len(kept))))
            assert store.delete_chat(deleted[-1]) is None
    assert deleted
    assert files(memory_folder) == ["chats.db"]
    content = store.path.read_bytes()
    assert [mark for mark in deleted if mark.encode() in content] == []
    assert all(mark.encode() in content for mark in kept)
    assert {chat["id"] for chat in store.list_chats()} == set(kept)


def test_all_chats_can_be_deleted_at_once(store, memory_folder):
    assert store.delete_all() == ([], None)
    for number in range(30):
        save(store, f"chat{number}", f"mark{number}x" * 90, text("marked" * 900))
    deleted, problem = store.delete_all()
    assert len(deleted) == 30 and problem is None
    assert store.list_chats() == []
    assert files(memory_folder) == ["chats.db"]
    assert b"mark" not in store.path.read_bytes()
    save(store, "new")
    assert len(store.list_chats()) == 1


def test_deleting_an_unknown_chat_is_no_error(store):
    save(store, "a")
    assert store.delete_chat("b") is None
    assert len(store.list_chats()) == 1


def test_a_deleted_chat_does_not_come_back(store):
    turn, _ = save(store, "a")
    store.delete_chat("a")
    with pytest.raises(ChatDeletedError):
        store.add_event(turn, text("late"))
    with pytest.raises(ChatDeletedError):
        save(store, "a", last_turn=turn)
    assert store.list_chats() == []
    # A new turn never gets the ID of the deleted one, which another window can still write to.
    new, _ = save(store, "b")
    assert new > turn


def test_an_interrupted_deletion_is_finished_later(store, monkeypatch):
    save(store, "a", "secret plan " * 500)
    clean_up = store._clean_up
    with closing(sqlite3.connect(store.path)) as other, monkeypatch.context() as patch:

        def while_another_window_reads(database):
            other.execute("BEGIN")
            other.execute("SELECT * FROM cleanup").fetchall()
            return clean_up(database)

        patch.setattr(chat_store, "BUSY_TIMEOUT_S", 0.05)
        patch.setattr(store, "_clean_up", while_another_window_reads)
        problem = store.delete_chat("a")
    assert problem.startswith("The chat is deleted, but parts of its text can still be in")
    assert store.list_chats() == []
    # Overwritten at least, if not cleaned up.
    assert b"secret plan" not in store.path.read_bytes()
    assert store.clean_up() is None
    with store._open() as database:
        assert database.execute("SELECT * FROM cleanup").fetchall() == []


def test_cleaning_up_does_not_create_the_file(store):
    assert store.clean_up() is None
    assert not store.path.exists()


def test_a_newer_version_adds_to_the_file_and_keeps_the_chats(store, monkeypatch):
    save(store, "a", "one", text("1"))
    step = ("ALTER TABLE chats ADD COLUMN color TEXT DEFAULT 'red'",)
    monkeypatch.setattr(chat_store, "MIGRATIONS", (*MIGRATIONS, step))
    assert store.load_chat("a").turns[0].events == [text("1")]
    with closing(sqlite3.connect(store.path)) as database:
        assert database.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS) + 1,)
        assert database.execute("SELECT color FROM chats").fetchall() == [("red",)]


def test_a_failed_migration_changes_nothing(store, monkeypatch):
    save(store, "a")
    step = ("ALTER TABLE chats ADD COLUMN color TEXT", "THIS IS NOT SQL")
    with monkeypatch.context() as patch, pytest.raises(HistoryError):
        patch.setattr(chat_store, "MIGRATIONS", (*MIGRATIONS, step))
        store.list_chats()
    assert len(store.list_chats()) == 1
    with closing(sqlite3.connect(store.path)) as database:
        columns = [row[1] for row in database.execute("PRAGMA table_info(chats)")]
    assert columns == ["id", "title", "updated_at"]


def test_a_file_from_a_newer_version_is_left_alone(store):
    save(store, "a")
    with closing(sqlite3.connect(store.path)) as database:
        database.execute("PRAGMA journal_mode = WAL")
        database.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    before = store.path.read_bytes()
    for use in (
        store.list_chats,
        store.clean_up,
        lambda: store.load_chat("a"),
        lambda: store.delete_chat("a"),
        lambda: save(store, "a"),
    ):
        with pytest.raises(HistoryError, match="newer version"):
            use()
    assert store.path.read_bytes() == before


@pytest.mark.parametrize("damage", ["not a database", "cut off", "a folder"])
def test_a_damaged_file_is_reported(store, damage):
    save(store, "a", "x" * 50_000)
    content = store.path.read_bytes()
    store.path.unlink()
    if damage == "a folder":
        store.path.mkdir()
    else:
        store.path.write_bytes(content[:9000] if damage == "cut off" else b"hello" * 5000)
    with pytest.raises(HistoryError, match=r"chats\.db"):
        store.load_chat("a")
