"""Let tests import bot.py without a real token or a Discord connection."""
import os

import discord

os.environ.setdefault("DISCORD_TOKEN", "test-token")
discord.Client.run = lambda self, *args, **kwargs: None
