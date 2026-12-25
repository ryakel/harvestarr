import re
from pathlib import Path

import pytest
from playwright.sync_api import expect


def row(page, title):
    return page.get_by_role("row").filter(has=page.get_by_role("button", name=title, exact=True))


def choose_filter(page, name):
    page.get_by_role("button", name="Filter").click()
    page.get_by_role("menuitemradio", name=name, exact=True).click()


@pytest.mark.parametrize("url_base", ["", "/harvestarr"])
def test_first_run_to_first_result(page, harvestarr, upstream, url_base):
    radarr = upstream("radarr")
    page.goto(harvestarr(url_base=url_base) + url_base + "/")

    page.get_by_label("Username").fill("owner")
    page.get_by_label("Password").fill("correct horse")
    page.get_by_role("button", name="Create Login").click()

    page.get_by_role("link", name="Add one").click()
    page.get_by_role("button", name="Add application").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Type").select_option("radarr")
    dialog.get_by_label(re.compile("^URL")).fill(radarr.url)
    dialog.get_by_label("API Key").fill("wrong")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_role("alert")).to_contain_text("API key was rejected")
    dialog.get_by_label("API Key").fill("demo")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_role("status")).to_contain_text("Connected to version")
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_be_hidden()

    page.get_by_role("link", name="Wanted").click()
    expect(row(page, "Glass Harbor")).to_be_visible()
    page.reload()
    expect(row(page, "Glass Harbor")).to_be_visible()


def test_login_and_logout(page, library):
    page.goto(f"{library.url}/wanted/movies")
    page.get_by_role("button", name="Log Out").click()
    page.get_by_label("Username").fill("owner")
    expect(page.get_by_text("Glass Harbor")).to_have_count(0)
    page.get_by_label("Password").fill("wrong password")
    page.get_by_role("button", name="Log In").click()
    expect(page.get_by_role("alert")).to_have_text("Incorrect username or password")
    page.get_by_label("Password").fill("correct horse")
    page.get_by_role("button", name="Log In").click()
    expect(page.get_by_role("button", name="Log Out")).to_be_visible()


def test_monitored_and_unmonitored_are_told_apart(page, library):
    page.goto(f"{library.url}/wanted/movies")
    wanted = row(page, "The Cartographer: Edge of the Map")
    expect(wanted.get_by_role("img", name="Monitored", exact=True)).to_be_visible()
    expect(row(page, "Midnight Bakery 2: Proof")).to_have_count(0)

    choose_filter(page, "Unmonitored")
    unwanted = row(page, "Midnight Bakery 2: Proof")
    expect(unwanted.get_by_role("img", name="Not monitored")).to_be_visible()
    expect(wanted).to_have_count(0)


def test_an_item_explains_itself(page, library):
    page.goto(f"{library.url}/wanted/movies")
    page.get_by_role("button", name="Why is The Long Way to Marrow missing?").click()
    link = page.get_by_role("link", name="Open in Radarr")
    assert link.get_attribute("href").startswith(f"{library.radarr.url}/movie/")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Radarr tracks this movie but has no file for it.")
    expect(dialog).to_contain_text("Movie title mismatch, manual import required")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()


def test_exclusions_survive_a_scan_and_a_reload(page, library):
    page.goto(f"{library.url}/wanted/episodes")
    first, last = "The Great Puddle Rescue (Part 1)", "Milo and the Very Tall Ladder"
    for title in (first, last):
        page.get_by_role("checkbox", name=f"Select {title}").check()
    page.get_by_role("button", name="Exclude Selected").click()
    expect(row(page, first)).to_have_count(0)

    page.goto(f"{library.url}/system/tasks")
    page.get_by_role("button", name="Run").last.click()
    page.goto(f"{library.url}/system/events")
    expect(page.get_by_text("Success", exact=True)).to_have_count(3)

    page.goto(f"{library.url}/wanted/episodes")
    expect(row(page, "The Great Puddle Rescue (Part 2)")).to_be_visible()
    expect(row(page, first)).to_have_count(0)
    choose_filter(page, "Excluded or Snoozed")
    expect(row(page, last)).to_be_visible()
    page.get_by_role("button", name=f"Restore {first}").click()
    expect(row(page, first)).to_have_count(0)
    choose_filter(page, "Wanted Now")
    expect(row(page, first)).to_be_visible()


def test_snoozing(page, library, tmp_path):
    page.goto(f"{library.url}/wanted/movies")
    page.get_by_role("button", name="Snooze Glass Harbor").click()
    page.screenshot(path=tmp_path / "snooze.png")
    page.get_by_role("dialog").get_by_role("button", name="1 Week").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(row(page, "Glass Harbor")).to_have_count(0)
    choose_filter(page, "Excluded or Snoozed")
    expect(row(page, "Glass Harbor")).to_contain_text("Snoozed Until")
    page.screenshot(path=tmp_path / "snoozed.png")
    page.get_by_role("button", name="Restore Glass Harbor").click()
    choose_filter(page, "Wanted Now")
    expect(row(page, "Glass Harbor")).to_be_visible()

    page.goto(f"{library.url}/wanted/collections")
    page.screenshot(path=tmp_path / "collections.png")
    page.get_by_role("button", name="Snooze The Cartographer Collection").click()
    page.get_by_role("dialog").get_by_role("button", name="30 Days").click()
    expect(page.get_by_role("heading", name="The Cartographer Collection")).to_have_count(0)


def test_notifications(page, library, tmp_path):
    page.goto(f"{library.url}/settings/notifications")
    page.get_by_role("button", name="Add notification").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Type").select_option("ntfy")
    expect(dialog.get_by_label("Name")).to_have_value("ntfy")
    # Nothing listens on this port.
    dialog.get_by_label("URL").fill("http://127.0.0.1:9/secret-topic")
    dialog.get_by_role("button", name="Send Test").click()
    expect(dialog).to_contain_text("Could not connect")
    dialog.get_by_label("Imported").uncheck()
    page.screenshot(path=tmp_path / "editor.png")
    dialog.get_by_role("button", name="Save").click()
    card = page.get_by_role("button", name="ntfy")
    expect(card).to_contain_text("127.0.0.1")
    expect(card).not_to_contain_text("Imported")
    expect(page.locator("body")).not_to_contain_text("secret-topic")
    page.screenshot(path=tmp_path / "page.png")
    card.click()
    dialog.get_by_role("button", name="Delete").click()
    expect(card).to_have_count(0)


def test_pushover_asks_for_its_keys_instead_of_a_url(page, library, tmp_path):
    page.goto(f"{library.url}/settings/notifications")
    page.get_by_role("button", name="Add notification").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Type").select_option("pushover")
    expect(dialog.get_by_label("Name")).to_have_value("Pushover")
    expect(dialog.get_by_label("URL")).to_have_count(0)
    expect(dialog.get_by_role("button", name="Send Test")).to_be_disabled()
    dialog.get_by_label("User Key").fill("short")
    dialog.get_by_label("Application Token").fill("a" * 30)
    dialog.get_by_role("button", name="Save").click()
    expect(dialog.get_by_role("alert")).to_contain_text("Enter the user key")
    page.screenshot(path=tmp_path / "pushover.png")
    dialog.get_by_label("User Key").fill("u" * 30)
    dialog.get_by_role("button", name="Save").click()
    page.get_by_role("button", name="Pushover").click()
    expect(dialog.get_by_label("User Key")).to_have_attribute("placeholder", "Unchanged")
    dialog.get_by_label("Imported").uncheck()
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_role("button", name="Pushover")).not_to_contain_text("Imported")


def test_collections(page, library):
    page.goto(f"{library.url}/wanted/collections")
    expect(page.get_by_role("progressbar", name="2 of 3 movies in your library")).not_to_have_count(
        0
    )
    heading = page.get_by_role("heading", name="The Cartographer Collection")
    page.get_by_role("button", name="Exclude The Cartographer Collection").click()
    expect(heading).to_have_count(0)
    page.goto(f"{library.url}/wanted/movies")
    expect(row(page, "Glass Harbor")).to_be_visible()
    expect(row(page, "The Cartographer: Edge of the Map")).to_have_count(0)


def test_an_outage_keeps_results_and_says_why(page, library):
    library.radarr.state.mode = "empty"
    page.goto(f"{library.url}/wanted/movies")
    page.get_by_role("button", name="Scan Now").click()

    status = page.get_by_role("navigation", name="Main").get_by_role("link", name="System")
    expect(status).to_have_text("System1")
    expect(row(page, "Glass Harbor")).to_be_visible()
    status.click()
    page.get_by_role("button", name="It really is empty").click()
    expect(page.get_by_role("dialog")).to_contain_text("Harvestarr kept its last results")
    page.get_by_role("button", name="Clear Results").click()
    expect(page.get_by_text("No issues with your configuration")).to_be_visible()


def in_time_zone(page, name):
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setTimezoneOverride", {"timezoneId": name})


def test_calendar(page, library, tmp_path):
    in_time_zone(page, "America/Chicago")
    page.goto(library.url)
    page.get_by_role("link", name="Calendar").click()
    heading = page.get_by_role("heading", level=2)
    this_month = heading.inner_text()
    expect(page.locator(".day.today")).to_have_count(1)
    expect(page.locator(".release").first).to_be_visible()
    page.screenshot(path=tmp_path / "calendar.png")

    page.get_by_role("button", name="Next month").click()
    expect(heading).not_to_have_text(this_month)
    page.go_back()
    expect(heading).to_have_text(this_month)
    page.get_by_role("button", name="Previous month").click()
    page.reload()
    expect(heading).not_to_have_text(this_month)
    page.get_by_role("button", name="Today").click()
    expect(heading).to_have_text(this_month)

    # Out on July 1, which is still June 30 in Chicago when it is midnight UTC.
    page.goto(f"{library.url}/calendar?month=2024-07")
    first = page.get_by_role("listitem").filter(has=page.locator('time[datetime="2024-07-01"]'))
    first.get_by_role("button", name="Glass Harbor").click()
    expect(page.get_by_role("dialog")).to_contain_text("Radarr tracks this movie")
    page.keyboard.press("Escape")

    page.goto(f"{library.url}/calendar?month=1994-07")
    expect(page.get_by_text("0 items")).to_be_visible()
    choose_filter(page, "Unmonitored")
    expect(page.get_by_role("button", name="A Field Guide to Ghosts")).to_be_visible()
    page.goto(f"{library.url}/calendar?month=nonsense")
    expect(heading).to_have_text(this_month)


def test_a_movie_is_dated_the_same_everywhere(page, library):
    in_time_zone(page, "America/Chicago")
    page.goto(f"{library.url}/wanted/movies")
    page.get_by_role("button", name="Options").click()
    page.get_by_label("Release Date").check()
    page.get_by_role("dialog").get_by_role("button", name="Close").last.click()
    expect(row(page, "Glass Harbor")).to_contain_text("Jul 1, 2024")


def test_the_calendar_says_when_nothing_was_read(page, harvestarr):
    url = harvestarr()
    login = {"username": "owner", "password": "correct horse"}
    assert page.context.request.post(f"{url}/api/v1/auth/setup", data=login).ok
    page.goto(f"{url}/calendar")
    expect(page.get_by_text("No application is connected")).to_be_visible()


def test_the_calendar_on_a_phone(page, library, tmp_path):
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{library.url}/calendar")
    # Days of other months are left out here.
    expect(page.locator(".day:not(.outside) .release").first).to_be_visible()
    assert page.evaluate("document.querySelector('.page-body').scrollWidth") <= 375
    page.screenshot(path=tmp_path / "phone.png")


@pytest.mark.parametrize("path", ["wanted/movies", "wanted/episodes", "system/events"])
def test_a_phone_never_scrolls_sideways(page, library, path):
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{library.url}/{path}")
    expect(page.get_by_role("table")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    page.get_by_role("button", name="Menu").click()
    page.get_by_role("link", name="Settings").click()
    expect(page.get_by_role("heading", name="Applications").first).to_be_attached()


def test_searching_is_opt_in(page, library, tmp_path):
    page.goto(f"{library.url}/wanted/movies")
    button = page.get_by_role("button", name="Search for Glass Harbor")
    expect(row(page, "Glass Harbor")).to_be_visible()
    expect(button).to_have_count(0)

    page.goto(f"{library.url}/settings/applications")
    page.get_by_role("button", name="Radarr").click()
    page.get_by_label("Allow Searches").check()
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Searches Allowed")).to_be_visible()

    page.goto(f"{library.url}/wanted/movies")
    button.click()
    expect(page.get_by_text("Search Started")).to_be_visible()
    button.click()
    expect(page.get_by_text("This was already done in the last 10 minutes")).to_be_visible()
    # Already in the queue, so there is nothing to offer.
    expect(row(page, "Saltmarsh Rising")).to_be_visible()
    expect(page.get_by_role("button", name="Search for Saltmarsh Rising")).to_have_count(0)
    page.set_viewport_size({"width": 375, "height": 812})  # the fullest toolbar
    page.screenshot(path=tmp_path / "phone.png")
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    page.set_viewport_size({"width": 1280, "height": 900})

    page.get_by_role("link", name="Activity").click()
    page.get_by_role("link", name="History").click()
    expect(page.get_by_role("row").filter(has_text="Glass Harbor (2024)")).to_have_count(2)
    expect(page.get_by_text("Release Grabbed")).to_be_visible(timeout=30_000)


def test_interactive_search(page, library, upstream):
    api, url = page.context.request, library.url
    prowlarr = upstream("prowlarr")
    page.goto(f"{url}/settings/sources")
    page.get_by_role("button", name="Add source").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label(re.compile("^URL")).fill(prowlarr.url)
    dialog.get_by_label("API Key").fill("demo")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_role("status")).to_contain_text("Connected to version")
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_be_hidden()

    sonarr = next(a for a in api.get(f"{url}/api/v1/application").json() if a["kind"] == "sonarr")
    body = {"kind": "sonarr", "name": "Sonarr", "baseUrl": sonarr["baseUrl"], "allowSearch": True}
    assert api.put(f"{url}/api/v1/application/{sonarr['id']}", data=body).ok

    page.goto(f"{url}/wanted/episodes")
    page.get_by_role("button", name="Interactive search for Low Tide").click()
    expect(dialog.get_by_role("row")).to_have_count(4)  # heading and three releases
    expect(dialog.get_by_text("Has Other Episodes")).to_have_count(1)
    expect(dialog.get_by_text("1 other result left out")).to_be_visible()
    title = dialog.locator("td.release-title").first
    assert title.bounding_box()["width"] >= 260, "titles must stay readable"
    grab = dialog.get_by_role("button", name="Grab Harbor.Lights.S02E05.1080p")
    grab.click()
    expect(dialog.get_by_text("Accepted for download")).to_be_visible()
    expect(grab).to_be_disabled()
    assert len(library.sonarr.state.pushed) == 1


def test_downloading_an_episode_from_a_stream(page, library, tmp_path):
    url, api = library.url, page.context.request
    [sonarr] = [
        row for row in api.get(f"{url}/api/v1/application").json() if row["kind"] == "sonarr"
    ]
    page.goto(f"{url}/settings/applications")
    page.get_by_role("button", name="Sonarr").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Allow Imports").check()
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Imports Allowed")).to_be_visible()

    page.goto(f"{url}/settings/streams")
    page.get_by_role("button", name="Add stream").click()
    dialog.get_by_role("combobox", name="For", exact=True).select_option(
        label=f"Harbor Lights ({sonarr['name']})"
    )
    dialog.get_by_label(re.compile("^URL")).fill("https://elsewhere.example/@harbor")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_text("elsewhere.example is not an allowed site")).to_be_visible()
    dialog.get_by_label(re.compile("^URL")).fill("https://www.youtube.com/@harbor")
    dialog.get_by_label("Title Must Contain").fill("Harbor")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_text("7 videos. They match 1 of")).to_be_visible()
    page.screenshot(path=tmp_path / "stream.png")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_role("button", name="Harbor Lights")).to_be_visible()

    page.goto(f"{url}/wanted/episodes")
    page.get_by_role("button", name="Interactive search for Low Tide").click()
    expect(dialog.get_by_role("row")).to_have_count(3)  # heading and two videos
    page.screenshot(path=tmp_path / "videos.png")
    dialog.get_by_role("button", name="Download Harbor Lights: Low Tide", exact=True).click()
    dialog.get_by_role("link", name="queue").click()
    expect(page.get_by_role("heading", name="Queue")).to_be_attached()
    expect(page.get_by_text("Imported", exact=True)).to_be_visible(timeout=30_000)
    page.screenshot(path=tmp_path / "queue.png")
    assert len(library.sonarr.state.imported) == 1

    page.goto(f"{url}/wanted/episodes")
    expect(page.get_by_role("table")).to_be_visible()
    expect(page.get_by_role("button", name="Low Tide", exact=True)).to_have_count(0)


def test_letting_sonarr_choose(page, library, tmp_path):
    page.goto(f"{library.url}/settings/applications")
    dialog = page.get_by_role("dialog")
    page.get_by_role("button", name="Radarr").click()
    dialog.get_by_label("Allow Imports").check()
    expect(dialog.get_by_label("Let Sonarr Choose")).to_have_count(0)
    dialog.get_by_role("button", name="Cancel").click()

    page.get_by_role("button", name="Sonarr").click()
    choose = dialog.get_by_label("Let Sonarr Choose")
    expect(choose).to_have_count(0)
    dialog.get_by_label("Allow Imports").check()
    choose.check()
    expect(dialog.get_by_text("Save, then open this again")).to_be_visible()
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)

    page.get_by_role("button", name="Sonarr").click()
    steps = dialog.get_by_role("region", name="What to enter in Sonarr")
    expect(steps.get_by_text("/newznab")).to_be_visible()
    key = steps.get_by_label("API Key for Both").input_value()
    assert re.fullmatch("[0-9a-f]{32}", key)
    steps.scroll_into_view_if_needed()
    page.screenshot(path=tmp_path / "choose.png")
    page.set_viewport_size({"width": 390, "height": 844})
    steps.scroll_into_view_if_needed()
    page.screenshot(path=tmp_path / "choose-phone.png")
    dialog.get_by_label("Allow Imports").uncheck()
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)
    answer = page.context.request.get(f"{library.url}/newznab/api?t=search&apikey={key}")
    assert "<error" in answer.text()


def test_downloading_a_movie_from_a_stream(page, library, tmp_path):
    url = library.url
    page.goto(f"{url}/settings/applications")
    page.get_by_role("button", name="Radarr").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Allow Imports").check()
    expect(dialog.get_by_text("Staging Folder in Radarr")).to_be_visible()
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Imports Allowed")).to_be_visible()

    page.goto(f"{url}/settings/streams")
    page.get_by_role("button", name="Add stream").click()
    what = dialog.get_by_role("combobox", name="For", exact=True)
    what.select_option(label="Harbor Lights (Sonarr)")
    dialog.get_by_label("Automatic", exact=True).check()
    what.select_option(label="All Movies (Radarr)")
    expect(dialog.get_by_label("Automatic", exact=True)).to_have_count(0)
    dialog.get_by_label(re.compile("^URL")).fill("https://www.youtube.com/@films")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_text("7 videos. They match 2 of")).to_be_visible()
    expect(dialog.get_by_text("Glass Harbor (2024)", exact=True)).to_be_visible()
    page.screenshot(path=tmp_path / "stream.png")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_role("button", name="All Movies")).to_be_visible()

    page.goto(f"{url}/wanted/movies")
    page.get_by_role("button", name="Interactive search for Glass Harbor").click()
    page.screenshot(path=tmp_path / "videos.png")
    dialog.get_by_role("button", name="Download Glass Harbor (2024) Full Movie").click()
    dialog.get_by_role("link", name="queue").click()
    expect(page.get_by_text("Imported", exact=True)).to_be_visible(timeout=30_000)
    [file] = library.radarr.state.imported
    assert "Glass Harbor (2024)" in file["path"]


def test_an_automatic_stream_with_shared_settings(page, library, tmp_path):
    url = library.url
    page.goto(f"{url}/settings/applications")
    page.get_by_role("button", name="Sonarr").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Allow Imports").check()
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)

    page.goto(f"{url}/settings/streams")
    page.get_by_role("button", name="Add shared settings").click()
    dialog.get_by_label("Name", exact=True).fill("Harbor Media")
    dialog.get_by_label(re.compile("^URL")).fill("https://www.youtube.com/")
    dialog.get_by_label("Title Must Contain").fill("Harbor")
    dialog.get_by_label("Skip videos that are only a part").check()
    dialog.get_by_label("Hours to wait").fill("6")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_role("button", name="Harbor Media")).to_be_visible()

    page.get_by_role("button", name="Add stream").click()
    dialog.get_by_role("combobox", name="For", exact=True).select_option(
        label="Harbor Lights (Sonarr)"
    )
    dialog.get_by_label("Shared Settings").select_option(label="Harbor Media")
    expect(dialog.get_by_label("Title Must Contain")).to_have_count(0)
    dialog.get_by_label("Subtitles", exact=True).uncheck()
    dialog.get_by_label(re.compile("^URL")).fill("@harbor")
    dialog.get_by_label("Automatic", exact=True).check()
    page.screenshot(path=tmp_path / "automatic.png")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("https://www.youtube.com/@harbor")).to_be_visible()
    expect(dialog).to_have_count(0)

    page.get_by_label("Extra Seconds Between Downloads").fill("3")
    page.get_by_role("button", name="Save Options").click()
    expect(page.get_by_role("button", name="Save Options")).to_be_disabled()
    page.screenshot(path=tmp_path / "streams.png", full_page=True)

    page.goto(f"{url}/activity/queue")
    expect(page.get_by_text("Imported", exact=True)).to_be_visible(timeout=30_000)
    expect(page.get_by_role("cell", name="Automatic")).to_be_visible()
    page.goto(f"{url}/activity/history")
    expect(page.get_by_text("Import (Automatic)")).to_be_visible()
    [file] = library.sonarr.state.imported
    assert "S02E05" in file["path"]
    page.goto(f"{url}/settings/streams")
    expect(page.get_by_label("Extra Seconds Between Downloads")).to_have_value("3")


def test_settings_that_used_to_be_in_a_file(page, library, tmp_path):
    url = library.url
    page.goto(f"{url}/settings/general")
    # The environment sets this one here, so it can't be changed.
    expect(page.get_by_label("Staging Folder")).to_be_disabled()
    expect(page.get_by_text("Set by HARVESTARR_STAGING_DIR")).to_be_visible()
    page.get_by_label("Minutes Between Scans").fill("90")
    page.get_by_label("Allowed Sites").fill("youtube.com, videos.example")
    page.get_by_role("button", name="Save Settings").click()
    expect(page.get_by_role("button", name="Save Settings")).to_be_disabled()
    page.screenshot(path=tmp_path / "general.png", full_page=True)
    page.goto(f"{url}/system/tasks")
    expect(page.get_by_text("90 minutes").first).to_be_visible()

    page.goto(f"{url}/settings/streams")
    cookies = "# Netscape HTTP Cookie File\n.videos.example\tTRUE\t/\tTRUE\t0\tid\tx\n"
    page.get_by_label("Add a File").set_input_files(
        {"name": "members.txt", "mimeType": "text/plain", "buffer": cookies.encode()}
    )
    expect(page.get_by_role("button", name="Delete members.txt")).to_be_visible()

    page.get_by_role("button", name="Import config.yml").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("File").set_input_files(
        Path(__file__).parents[1] / "fixtures/stream_harvestarr_config.yml"
    )
    expect(dialog.get_by_text("Scan interval: 90 → 45")).to_be_visible()
    page.screenshot(path=tmp_path / "import.png")
    dialog.get_by_role("button", name="Import").click()
    expect(dialog.get_by_text("Imported", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close").last.click()
    expect(page.get_by_role("button", name="Harbor Lights")).to_have_count(4)
    page.screenshot(path=tmp_path / "streams.png", full_page=True)
    page.get_by_role("button", name="Members", exact=False).first.click()
    expect(dialog.get_by_role("combobox", name="Cookies File")).to_have_value("members.txt")


def test_which_source_goes_first(page, library, upstream, tmp_path):
    url, api = library.url, page.context.request
    [sonarr] = [
        row for row in api.get(f"{url}/api/v1/application").json() if row["kind"] == "sonarr"
    ]
    body = {"kind": "sonarr", "name": "Sonarr", "baseUrl": sonarr["baseUrl"]}
    body |= {"allowSearch": True, "allowImport": True}
    assert api.put(f"{url}/api/v1/application/{sonarr['id']}", data=body).ok
    source = {"name": "Prowlarr", "baseUrl": upstream("prowlarr").url, "apiKey": "demo"}
    assert api.post(f"{url}/api/v1/source", data=source).ok
    stream = {"applicationId": sonarr["id"], "seriesKey": "tvdb-series:400001"}
    stream |= {"url": "https://www.youtube.com/@harbor"}
    assert api.post(f"{url}/api/v1/stream", data=stream).ok
    dialog = page.get_by_role("dialog")

    def order():
        page.goto(f"{url}/wanted/episodes")
        page.get_by_role("button", name="Interactive search for Low Tide").click()
        expect(dialog.get_by_role("table")).to_have_count(2)
        return dialog.get_by_role("heading", level=3).all_inner_texts()

    assert order() == ["Stream", "Indexers"]
    page.goto(f"{url}/settings/sources")
    page.get_by_label("First Choice").select_option(label="Indexers, through Sonarr or Radarr")
    page.get_by_label("Hours for Sonarr").fill("12")
    save = page.get_by_role("button", name="Save Order")
    save.click()
    expect(save).to_be_disabled()
    page.screenshot(path=tmp_path / "order.png", full_page=True)
    assert order() == ["Indexers", "Stream"]
    page.screenshot(path=tmp_path / "both.png")
    # The stream itself has the last word.
    page.goto(f"{url}/settings/streams")
    page.get_by_role("button", name="Harbor Lights").click()
    dialog.get_by_label("Goes First").select_option(label="This stream")
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)
    assert order() == ["Stream", "Indexers"]


def test_a_scan_that_finishes_while_the_page_loads_is_not_missed(page, library):
    asked = []

    def just_before_it_finished(route):
        asked.append(route)
        response = route.fetch()
        if len(asked) > 1:
            return route.fulfill(response=response)
        rows = [row | {"status": "running"} for row in response.json()]
        return route.fulfill(response=response, json=rows)

    page.route("**/api/v1/system/event", just_before_it_finished)
    page.reload()
    expect(page.get_by_text("Success", exact=True)).to_have_count(2)


def test_a_visit_starts_with_what_is_wanted_now(page, library):
    page.goto(library.url)
    choose_filter(page, "Not Yet Available")
    expect(page.get_by_text("Showing: Not Yet Available")).to_be_visible()
    page.goto(library.url)
    expect(page.get_by_text("Showing: Wanted Now")).to_be_visible()
    expect(row(page, "Glass Harbor")).to_be_visible()


def test_a_stream_can_be_saved_before_the_lists_arrive(page, library):
    url, api = library.url, page.context.request
    [sonarr] = [a for a in api.get(f"{url}/api/v1/application").json() if a["kind"] == "sonarr"]
    shared = {"title": "Kids", "url": "https://www.youtube.com/"}
    shared = api.post(f"{url}/api/v1/stream/service", data=shared)
    assert shared.ok, shared.text()
    stream = {"applicationId": sonarr["id"], "seriesKey": "tvdb-series:400001"}
    stream |= {"url": "@harbor", "serviceId": shared.json()["id"], "inherit": ["matching"]}
    added = api.post(f"{url}/api/v1/stream", data=stream)
    assert added.ok, added.text()

    held = []
    page.route("**/api/v1/stream/series", held.append)
    page.goto(f"{url}/settings/streams")
    page.get_by_role("button", name="Harbor Lights").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Series").first).to_have_value(f"{sonarr['id']}/tvdb-series:400001")
    dialog.get_by_label("Enabled").uncheck()
    with page.expect_request(lambda request: request.method == "PUT"):
        dialog.get_by_role("button", name="Save").click()


def test_a_phone_does_not_zoom_in_on_a_field(page, library):
    page.set_viewport_size({"width": 393, "height": 852})
    page.goto(f"{library.url}/settings/sources")
    size = "element => parseFloat(getComputedStyle(element).fontSize)"
    assert page.get_by_label("First Choice").evaluate(size) >= 16
    assert page.evaluate("document.querySelector('.page-body').scrollWidth") <= 393


def test_requests(page, library, upstream, tmp_path):
    seerr = upstream("seerr")
    nav = page.get_by_role("navigation", name="Main")
    page.goto(f"{library.url}/wanted/movies")
    expect(nav.get_by_role("link", name="Missing Movies")).to_be_visible()
    expect(nav.get_by_role("link", name="Requests")).to_have_count(0)

    page.goto(f"{library.url}/settings/applications")
    page.get_by_role("button", name="Connect Seerr").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("formerly Overseerr")
    page.screenshot(path=tmp_path / "connect.png")
    dialog.get_by_label(re.compile("^URL")).fill(seerr.url)
    dialog.get_by_label("API Key").fill("wrong")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_role("alert")).to_contain_text("API key was rejected")
    dialog.get_by_label("API Key").fill("demo")
    dialog.get_by_role("button", name="Test").click()
    expect(dialog.get_by_role("status")).to_contain_text("Connected to version 3.5.2")
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("button", name=re.compile("^Seerr"))).to_contain_text("Connected")
    page.screenshot(path=tmp_path / "settings.png")

    page.get_by_role("link", name="Wanted").click()
    nav.get_by_role("link", name="Requests").click()
    lost = page.get_by_role("row").filter(has_text="The Winter Ferry")
    expect(lost).to_contain_text("Not in Radarr", timeout=20_000)
    expect(lost.get_by_role("link")).to_have_attribute("href", f"{seerr.url}/movie/70001")
    expect(page.get_by_role("row").filter(has_text="Harbor Lights")).to_contain_text("2 Missing")
    expect(page.get_by_role("row").filter(has_text="Paper Moons")).to_contain_text("june")
    expect(page.get_by_text("Eleven Kinds of Rain")).to_have_count(0)
    page.screenshot(path=tmp_path / "requests.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(500)  # the menu slides away
    page.screenshot(path=tmp_path / "requests-phone.png")
    page.set_viewport_size({"width": 1280, "height": 900})

    page.get_by_role("button", name="Why is Glass Harbor missing?").first.click()
    expect(dialog).to_contain_text("Requested in Seerr by june, mira.")
    page.keyboard.press("Escape")
    choose_filter(page, "All")
    expect(page.get_by_role("row").filter(has_text="Eleven Kinds")).to_contain_text("Arrived")

    seerr.state.mode = "offline"
    page.get_by_role("button", name="Scan Now").click()
    expect(page.get_by_text("Seerr could not be read")).to_be_visible(timeout=40_000)
    expect(page.get_by_role("row").filter(has_text="Eleven Kinds")).to_be_visible()


def test_library(page, library, tmp_path):
    nav = page.get_by_role("navigation", name="Main")
    page.goto(f"{library.url}/wanted/movies")
    nav.get_by_role("link", name="Library").click()
    posters = page.locator(".poster")
    expect(posters.filter(has_text="Glass Harbor")).to_contain_text("Missing")
    expect(page.locator(".poster-blank")).to_have_text(["Saltmarsh"])
    loaded = "() => [...document.querySelectorAll('.poster img')].some((i) => i.naturalWidth > 0)"
    page.wait_for_function(loaded)
    page.screenshot(path=tmp_path / "movies.png")
    posters.filter(has_text="Glass Harbor").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Radarr has no file for it.")
    dialog.get_by_role("button", name="Why is it missing?").click()
    expect(dialog).to_contain_text("What Harvestarr checked")
    page.keyboard.press("Escape")
    expect(dialog).to_contain_text("Radarr has no file for it.")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()

    nav.get_by_role("link", name="Series").click()
    expect(posters.filter(has_text="Harbor Lights")).to_contain_text("Missing")
    page.screenshot(path=tmp_path / "series.png")
    posters.filter(has_text="Harbor Lights").click()
    expect(dialog.get_by_role("heading", name="Season 2")).to_be_visible()
    page.screenshot(path=tmp_path / "details.png")
    page.keyboard.press("Escape")

    page.get_by_role("button", name="View").click()
    page.get_by_role("menuitemradio", name="Table").click()
    expect(page.get_by_role("row").filter(has_text="Harbor Lights")).to_contain_text("/")
    page.screenshot(path=tmp_path / "table.png")
    page.reload()
    expect(page.get_by_role("table")).to_be_visible()
    page.get_by_role("searchbox").fill("no such thing")
    expect(page.get_by_role("table")).to_have_count(0)

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{library.url}/library/movies")
    expect(posters.first).to_be_visible()
    page.wait_for_function(loaded)
    page.screenshot(path=tmp_path / "phone.png")


def test_adding_and_removing(page, library, tmp_path):
    dialog = page.get_by_role("dialog")
    page.goto(f"{library.url}/library/movies")
    poster = page.locator(".poster")
    expect(poster.filter(has_text="Eleven Kinds of Rain")).to_be_visible()
    expect(page.get_by_role("button", name="Add Movie")).to_have_count(0)  # until it is allowed

    page.goto(f"{library.url}/settings/applications")
    page.get_by_role("button", name=re.compile("^Radarr")).click()
    dialog.get_by_label("Allow Adding and Removing").check()
    page.screenshot(path=tmp_path / "setting.png")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Changes Allowed")).to_be_visible()

    page.goto(f"{library.url}/library/movies")
    page.get_by_role("button", name="Add Movie").click()
    dialog.get_by_role("searchbox").fill("lantern")
    dialog.get_by_role("button", name="Search").click()
    found = dialog.get_by_role("listitem").filter(has_text="Lantern Keeper")
    expect(found).to_have_count(2)
    page.screenshot(path=tmp_path / "found.png")
    found.filter(has_text="2019").get_by_role("button").click()
    expect(dialog.get_by_label("Folder")).to_have_value("/media")
    dialog.get_by_label("Quality Profile").select_option("HD-1080p")
    page.screenshot(path=tmp_path / "choose.png")
    dialog.get_by_role("button", name="Add to Radarr").click()
    expect(dialog.get_by_text("Radarr added it")).to_be_visible()
    dialog.get_by_role("button", name="Close").last.click()
    expect(poster.filter(has_text="The Lantern Keeper")).to_be_visible(timeout=20_000)

    page.goto(f"{library.url}/wanted/collections")
    page.get_by_role("button", name="Add Copper Canyon: Origins").click()
    expect(dialog.get_by_label("Quality Profile")).to_have_value("4")  # remembered
    dialog.get_by_role("button", name="Add to Radarr").click()
    expect(dialog.get_by_text("Radarr added it")).to_be_visible()

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{library.url}/library/movies")
    poster.filter(has_text="Eleven Kinds of Rain").click()
    dialog.get_by_role("button", name="Remove").click()
    expect(dialog).to_contain_text("Your files stay on disk")
    dialog.get_by_label(re.compile("lists add it again")).check()
    page.screenshot(path=tmp_path / "remove.png")
    dialog.get_by_role("button", name="Remove from Radarr").click()
    expect(dialog.get_by_text("kept its files")).to_be_visible()
    dialog.get_by_role("button", name="Close").last.click()
    expect(poster.filter(has_text="Eleven Kinds of Rain")).to_have_count(0)

    page.set_viewport_size({"width": 1280, "height": 900})
    library.radarr.state.sync_level = "removeAndDelete"
    page.goto(f"{library.url}/library/lists")
    expect(page.get_by_text("deletes their files")).to_be_visible()
    row = page.get_by_role("row")
    expect(row.filter(has_text="Festival Winners")).to_contain_text("On")
    expect(row.filter(has_text="Maybe Someday")).to_contain_text("Only Suggests")
    expect(page.get_by_role("button", name="Turn off Family Watchlist")).to_have_count(0)  # Sonarr
    page.screenshot(path=tmp_path / "lists.png", full_page=True)
    page.get_by_role("button", name="Turn off Festival Winners").click()
    expect(page.get_by_role("button", name="Turn on Festival Winners")).to_be_visible()
    page.get_by_role("button", name="Unblock Eleven Kinds of Rain").click()
    expect(row.filter(has_text="Eleven Kinds of Rain")).to_have_count(0)
    expect(row.filter(has_text="The Beige Room")).to_be_visible()
    assert len(library.radarr.state.excluded) == 1
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()  # so that the menu isn't sliding away in the picture
    expect(page.get_by_role("button", name="Turn on Festival Winners")).to_be_visible()
    page.screenshot(path=tmp_path / "lists-phone.png")
    assert page.evaluate("document.querySelector('.page-body').scrollWidth") <= 390
