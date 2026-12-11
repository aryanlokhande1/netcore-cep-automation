"""The one call that gives a file to the browser. Choosing the file uploads it at once."""
from browser.observed_control import stagehand_locator

TIMEOUT_MS = 20_000


async def select_file(browser, selector, identity, path):
    """Put ``path`` into the exact input that was observed."""
    locator = await stagehand_locator(browser, selector, identity)
    await locator.set_input_files(str(path), timeout=TIMEOUT_MS)
