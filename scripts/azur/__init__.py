"""Cloud Azur Promilia workflows. Importing the package is offline."""

DAILY_WORK = ("harvest", "home-crop-harvest", "free-gift", "home-shop", "home-refill-seeds",
              "home-seed-priority", "home-cook-bobo", "home-feed-bobo")
DAILY_FINAL_REWARDS = ("daily-activity", "weekly-activity", "travelogue")
DAILY = DAILY_WORK + DAILY_FINAL_REWARDS
WORLD = ("chest", "puzzle", "challenge", "wumi", "egg", "rare")


def plan():
    return {"game": "azur", "transport": "cloud", "entry": "scripts/azur_workflow.py",
            "daily": list(DAILY), "final_reward_checks": list(DAILY_FINAL_REWARDS), "world": list(WORLD),
            "home_shop": "栗栗花小铺的所有可购种子，以可用家园硬币为限",
            "home_refill": "补入已有种子，将一星云棉、月麻、普通金麦排到播种队首",
            "home_food": {"recipe":"波波饼", "maximum_portions_per_game_day":200,
                          "feed":"全部持有的波波饼；确认零库存不放、不用其他食物"},
            "rare_sighting": "stop inputs, preserve frame and player map position, await operator"}
