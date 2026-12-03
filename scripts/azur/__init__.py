"""Cloud Azur Promilia workflows. Importing the package is offline."""

DAILY = ("harvest", "daily-activity", "weekly-activity", "free-gift", "home-shop")
WORLD = ("chest", "puzzle", "challenge", "wumi", "rare")


def plan():
    return {"game": "azur", "transport": "cloud", "entry": "scripts/azur_workflow.py",
            "daily": list(DAILY), "world": list(WORLD),
            "home_shop": "栗栗花小铺的所有可购种子，以可用家园硬币为限",
            "rare_sighting": "stop inputs, preserve frame and player map position, await operator"}
