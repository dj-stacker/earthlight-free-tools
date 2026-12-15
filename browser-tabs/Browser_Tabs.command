#!/bin/bash
# Browser_Tabs.command: double-click to open the Open Tabs page. Close this window to stop it.
# Browser Tabs, free software from EarthLight (https://earthlight.ca). MIT licence.
# In Login Items it also opens your start pages after a restart.
cd "$(dirname "$0")" && exec python3 browser_tabs.py --at-login
