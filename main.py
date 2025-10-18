import discord
from discord.ext import commands
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')

# Bot setup with intents
intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(intents=intents)

@bot.event
async def on_ready():
    print(f'{bot.user} has connected to Discord!')
    print(f'Bot is in {len(bot.guilds)} guilds')
    await bot.sync_commands()

@bot.event
async def on_application_command_error(ctx, error):
    """Global error handler for slash commands"""
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.respond(f"⏱️ This command is on cooldown. Try again in {error.retry_after:.2f}s", ephemeral=True)
    elif isinstance(error, commands.MissingPermissions):
        await ctx.respond("❌ You don't have permission to use this command.", ephemeral=True)
    else:
        await ctx.respond(f"❌ An error occurred: {str(error)}", ephemeral=True)
        print(f"Error: {error}")

# Load cogs
bot.load_extension('cogs.music')

if __name__ == '__main__':
    if not TOKEN:
        print("ERROR: No Discord token found. Please check your .env file.")
    else:
        bot.run(TOKEN)
