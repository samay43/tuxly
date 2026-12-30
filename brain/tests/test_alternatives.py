import pytest
import yaml

from tuxly_brain.tools.alternatives import load_alternatives, parse_alternatives, plain

GOOD = {
    "name": "Okular",
    "difference": "Reads PDFs, but doesn't edit them.",
    "flathub": "org.kde.okular",
    "verified": True,
    "dnf": "okular",
}


def parse(alternative=None, **app):
    """A list with one app. A setting that is None is left out."""
    alternative = {k: v for k, v in (GOOD | (alternative or {})).items() if v is not None}
    entry = {"app": "Acrobat", "alternatives": [alternative]} | app
    entry = {key: value for key, value in entry.items() if value is not None}
    return parse_alternatives(yaml.safe_dump({"Office": [entry]}))


def test_the_list_is_valid_and_covers_common_apps():
    apps = load_alternatives()
    names = {plain(name) for app in apps for name in (app.app, *app.aliases)}
    assert len(apps) >= 30
    assert len({app.category for app in apps}) >= 5
    assert {"microsoft office", "photoshop", "outlook", "notepad++", "itunes", "steam"} <= names


def test_an_app_that_exists_for_linux_is_marked_as_the_same():
    """Otherwise the same name would be presented as a different app, or the other way round."""
    for app in load_alternatives():
        for alternative in app.alternatives:
            names = {plain(name) for name in (app.app, *app.aliases)}
            assert alternative.same_app == (plain(alternative.name) in names), (
                f"{app.app}: {alternative.name}"
            )


def test_the_same_alternative_has_the_same_ids_everywhere():
    seen = {}
    for app in load_alternatives():
        for item in app.alternatives:
            ids = (item.flathub, item.verified, item.dnf, item.apt)
            assert seen.setdefault(item.name, ids) == ids, f"{app.app}: {item.name}"


def test_packages_that_only_fetch_a_snap_are_left_out():
    """In Ubuntu, these come from the Snap Store and not from Ubuntu's own repositories."""
    snaps = {"firefox", "thunderbird", "chromium-browser"}
    assert not [app.app for app in load_alternatives() for a in app.alternatives if a.apt in snaps]


def test_a_good_entry_is_read():
    [app] = parse(aliases=["Reader"], note="A note.")
    assert (app.category, app.app, app.aliases) == ("Office", "Acrobat", ("Reader",))
    assert (app.alternatives[0].flathub, app.alternatives[0].apt) == ("org.kde.okular", "")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"difference": None}, "difference must be a line of text"),
        ({"difference": " "}, "difference must be a line of text"),
        ({"difference": "Two\nlines."}, "difference must be a line of text"),
        ({"difference": "x" * 121}, "difference has 121 characters"),
        ({"flathub": None, "verified": None, "dnf": None}, "needs an ID"),
        ({"flathub": "okular"}, "flathub is not a valid ID: 'okular'"),
        ({"flathub": "org.kde.okular --system"}, "flathub is not a valid ID"),
        ({"dnf": "https://example.com/okular.rpm"}, "dnf is not a valid ID"),
        ({"apt": "-y"}, "apt is not a valid ID"),
        ({"apt": None, "dnf": 7}, "dnf is not a valid ID"),
        ({"verified": None}, "flathub and verified belong together"),
        ({"flathub": None}, "flathub and verified belong together"),
        ({"verified": "yes"}, "verified must be true or false"),
        ({"vendor": "https://example.com"}, "vendor must be one of: vscode, chrome"),
        ({"vendor": ["chrome"]}, "vendor must be one of: vscode, chrome"),
        ({"snap": "okular"}, r"unknown settings \['snap'\]"),
    ],
)
def test_a_bad_alternative_is_named(change, message):
    where = r"Office, app 1 \(Acrobat\), alternative 1 \(Okular\): "
    with pytest.raises(ValueError, match=where + message):
        parse(change)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"app": None}, "Office, app 1: app must be a line of text"),
        ({"url": "https://example.com"}, r"Office, app 1 \(Acrobat\): unknown settings"),
        (
            {"alternatives": None},
            r"Office, app 1 \(Acrobat\): needs alternatives, or a browser or note",
        ),
        ({"alternatives": []}, r"Office, app 1 \(Acrobat\): alternatives must be a list"),
        ({"alternatives": [{}]}, r"Office, app 1 \(Acrobat\), alternative 1: name must be"),
        ({"alternatives": [GOOD, GOOD]}, r"Office, app 1 \(Acrobat\): Okular is there twice"),
        ({"aliases": "Reader"}, r"Office, app 1 \(Acrobat\): aliases must be a list"),
        ({"aliases": ["ACROBAT"]}, r"Office \(Acrobat\): ACROBAT is already used by Acrobat"),
        ({"note": ""}, r"Office, app 1 \(Acrobat\): note must be a line of text"),
    ],
)
def test_a_bad_app_is_named(change, message):
    with pytest.raises(ValueError, match=message):
        parse(**change)


def test_an_app_can_do_without_alternatives_when_it_says_why():
    [app] = parse(alternatives=None, note="There is no good replacement.")
    assert app.alternatives == ()


@pytest.mark.parametrize("text", ["", "- a", "Office:", "Office: {app: Word}"])
def test_a_list_without_apps_is_refused(text):
    with pytest.raises(ValueError):
        parse_alternatives(text)


def test_a_syntax_error_says_where_it_is():
    with pytest.raises(ValueError, match=r"not valid YAML(.|\n)*line 2"):
        parse_alternatives("Office:\n  - app: Word: Excel")


def test_a_list_with_too_many_levels_is_refused():
    with pytest.raises(ValueError, match="too many levels"):
        parse_alternatives("[" * 100_000)


def test_nothing_is_dropped_because_a_key_is_there_twice():
    app = "\n- app: Word\n  note: A note."
    with pytest.raises(ValueError, match="line 1: Office is there twice"):
        parse_alternatives(f"Office:{app}\nOffice:{app}")
