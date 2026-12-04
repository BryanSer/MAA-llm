"""Cloud Azur Promilia workflows. Importing the package is offline."""

DAILY_WORK = ("harvest", "home-crop-harvest", "free-gift", "home-shop", "home-refill-seeds",
              "home-cook-bobo", "home-feed-bobo")
DAILY_FINAL_REWARDS = ("daily-activity", "weekly-activity")
DAILY = DAILY_WORK + DAILY_FINAL_REWARDS
WORLD = ("chest", "puzzle", "challenge", "wumi", "rare")


def plan():
    return {"game": "azur", "transport": "cloud", "entry": "scripts/azur_workflow.py",
            "daily": list(DAILY), "final_reward_checks": list(DAILY_FINAL_REWARDS), "world": list(WORLD),
            "home_shop": "栗栗花小铺的所有可购种子，以可用家园硬币为限",
            "home_refill": "一键补充作物种子，仅库存，不购买替代资源",
            "home_food": {"recipe":"波波饼", "maximum_portions_per_game_day":200,
                          "feed":"全部持有的波波饼；确认零库存不放、不用其他食物"},
            "rare_sighting": "stop inputs, preserve frame and player map position, await operator"}
