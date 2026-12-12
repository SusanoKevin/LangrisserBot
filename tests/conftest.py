"""Let tests import bot.py without a real token or a Discord connection."""
import functools
import os

import discord

import data

os.environ.setdefault("DISCORD_TOKEN", "test-token")
discord.Client.run = lambda self, *args, **kwargs: None

# Download each BannerNews/GitHub URL once per test run: many tests reload the data
data._fetch_url = functools.cache(data._fetch_url)
data._api_get = functools.cache(data._api_get)
