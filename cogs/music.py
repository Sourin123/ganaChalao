import discord
from discord.ext import commands
from discord.commands import slash_command, Option
import asyncio
import yt_dlp
import re
from typing import Optional
import urllib.parse

# yt-dlp options for extracting info and streaming
YTDL_OPTIONS = {
    'format': 'bestaudio/best',
    'extractaudio': True,
    'audioformat': 'mp3',
    'outtmpl': '%(extractor)s-%(id)s-%(title)s.%(ext)s',
    'restrictfilenames': True,
    'noplaylist': True,
    'nocheckcertificate': True,
    'ignoreerrors': False,
    'logtostderr': False,
    'quiet': True,
    'no_warnings': True,
    'default_search': 'ytsearch',
    'source_address': '0.0.0.0',
    'extract_flat': False,
}

# FFmpeg options for audio processing
FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn -filter:a "volume=0.5"'
}

# Initialize yt-dlp
ytdl = yt_dlp.YoutubeDL(YTDL_OPTIONS)


class Song:
    """Represents a song with metadata and playback information"""
    
    def __init__(self, url: str, title: str, duration: int, thumbnail: str, requester: discord.Member):
        """
        Initialize a Song object
        
        Args:
            url: Direct audio stream URL
            title: Song title
            duration: Duration in seconds
            thumbnail: Thumbnail image URL
            requester: Discord member who requested the song
        """
        self.url = url
        self.title = title
        self.duration = duration
        self.thumbnail = thumbnail
        self.requester = requester

    @classmethod
    async def from_query(cls, query: str, requester: discord.Member, loop=None):
        """
        Create a Song object from a search query or URL
        
        This method handles:
        - YouTube URLs and search queries
        - Spotify URLs (converts to YouTube search)
        - JioSaavn URLs (converts to YouTube search)
        
        Args:
            query: Search term or URL
            requester: Discord member requesting the song
            loop: Event loop (optional)
            
        Returns:
            Song object with extracted metadata
        """
        loop = loop or asyncio.get_event_loop()
        
        # Check if it's a Spotify URL
        if 'spotify.com' in query:
            query = await cls.extract_spotify_info(query, loop)
        # Check if it's a JioSaavn URL
        elif 'jiosaavn.com' in query or 'saavn.com' in query:
            query = await cls.extract_jiosaavn_info(query, loop)
        
        # Now search on YouTube
        try:
            # Use yt-dlp to extract info (runs in executor to avoid blocking)
            data = await loop.run_in_executor(
                None, 
                lambda: ytdl.extract_info(f"ytsearch:{query}", download=False)
            )
            
            if 'entries' in data:
                # Take first search result
                data = data['entries'][0]
            
            # Get the best audio stream URL
            url = data.get('url')
            if not url:
                # Fallback to formats if direct URL not available
                formats = data.get('formats', [])
                for fmt in formats:
                    if fmt.get('acodec') != 'none':
                        url = fmt.get('url')
                        break
            
            # Extract metadata
            title = data.get('title', 'Unknown Title')
            duration = data.get('duration', 0)
            thumbnail = data.get('thumbnail', '')
            
            return cls(url, title, duration, thumbnail, requester)
        
        except Exception as e:
            print(f"Error extracting song info: {e}")
            raise e

    @staticmethod
    async def extract_spotify_info(url: str, loop) -> str:
        """
        Extract song information from Spotify URL
        
        Instead of streaming from Spotify directly (which requires authentication),
        we extract the track name and artist, then search for it on YouTube.
        
        Args:
            url: Spotify track URL
            loop: Event loop
            
        Returns:
            Search query string (e.g., "Artist - Song Title")
        """
        try:
            # Extract track ID from URL
            match = re.search(r'track/([a-zA-Z0-9]+)', url)
            if not match:
                return url
            
            # Use yt-dlp's built-in Spotify metadata extraction
            # This doesn't stream from Spotify but extracts track info
            data = await loop.run_in_executor(
                None, 
                lambda: ytdl.extract_info(url, download=False)
            )
            
            if data:
                title = data.get('title', '')
                artist = data.get('artist', '') or data.get('uploader', '')
                return f"{artist} - {title}" if artist else title
            
            return url
        except:
            # If extraction fails, return the original URL
            return url

    @staticmethod
    async def extract_jiosaavn_info(url: str, loop) -> str:
        """
        Extract song information from JioSaavn URL
        
        JioSaavn URLs contain song names in the path.
        We extract this and use it to search on YouTube.
        
        Args:
            url: JioSaavn track URL
            loop: Event loop
            
        Returns:
            Search query string
        """
        try:
            # JioSaavn URLs format: https://www.jiosaavn.com/song/song-name/id
            path_parts = url.split('/')
            if 'song' in path_parts:
                song_index = path_parts.index('song')
                if len(path_parts) > song_index + 1:
                    song_name = path_parts[song_index + 1]
                    # Convert URL-encoded string to readable text
                    song_name = urllib.parse.unquote(song_name).replace('-', ' ')
                    return song_name
            
            return url
        except:
            return url

    def format_duration(self) -> str:
        """
        Format duration in MM:SS or HH:MM:SS format
        
        Returns:
            Formatted duration string
        """
        if self.duration == 0:
            return "Unknown"
        
        hours = self.duration // 3600
        minutes = (self.duration % 3600) // 60
        seconds = self.duration % 60
        
        if hours > 0:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"


class MusicPlayer:
    """
    Music player for a guild (server)
    
    Manages queue, playback, history, and autoplay for a single Discord server.
    Each guild gets its own MusicPlayer instance.
    """
    
    def __init__(self, ctx):
        """
        Initialize the music player
        
        Args:
            ctx: Discord application context
        """
        self.bot = ctx.bot
        self.guild = ctx.guild
        self.channel = ctx.channel
        self.queue = []  # List of Song objects waiting to be played
        self.history = []  # List of previously played songs
        self.current = None  # Currently playing Song
        self.voice_client: Optional[discord.VoiceClient] = None
        self.autoplay = True  # Enable autoplay by default
        self.loop = asyncio.get_event_loop()

    async def add_to_queue(self, song: Song):
        """
        Add a song to the queue
        
        Args:
            song: Song object to add
        """
        self.queue.append(song)

    async def play_next(self):
        """
        Play the next song in queue
        
        This method is called automatically after a song finishes.
        It handles queue management, history tracking, and autoplay.
        """
        if len(self.queue) > 0:
            # Get next song from queue
            self.current = self.queue.pop(0)
            self.history.append(self.current)
            
            # Keep history manageable (last 50 songs)
            if len(self.history) > 50:
                self.history.pop(0)
            
            # Create FFmpeg audio source
            audio_source = discord.FFmpegPCMAudio(self.current.url, **FFMPEG_OPTIONS)
            
            # Play the song with callback for when it ends
            self.voice_client.play(
                audio_source,
                after=lambda e: asyncio.run_coroutine_threadsafe(self.on_song_end(e), self.loop)
            )
            
            # Send now playing embed
            await self.send_now_playing()
        
        elif self.autoplay and len(self.history) > 0:
            # Queue is empty, trigger autoplay
            await self.autoplay_next()
        else:
            # Queue is empty and autoplay is off, stop playing
            self.current = None

    async def on_song_end(self, error):
        """
        Callback function called when a song finishes playing
        
        Args:
            error: Any error that occurred during playback
        """
        if error:
            print(f"Player error: {error}")
        
        # Play next song in queue
        await self.play_next()

    async def autoplay_next(self):
        """
        Automatically play a related song based on the last track
        
        This feature keeps music playing when the queue is empty.
        It searches for songs related to the last played track.
        """
        try:
            if not self.history:
                return
            
            last_song = self.history[-1]
            
            # Search for related songs (get 5 results)
            search_query = f"{last_song.title} related music"
            data = await self.loop.run_in_executor(
                None, 
                lambda: ytdl.extract_info(f"ytsearch5:{search_query}", download=False)
            )
            
            if 'entries' in data and len(data['entries']) > 1:
                # Skip the first result (likely the same song) and take the second
                next_song_data = data['entries'][1]
                
                # Extract stream URL
                url = next_song_data.get('url')
                if not url:
                    formats = next_song_data.get('formats', [])
                    for fmt in formats:
                        if fmt.get('acodec') != 'none':
                            url = fmt.get('url')
                            break
                
                # Extract metadata
                title = next_song_data.get('title', 'Unknown Title')
                duration = next_song_data.get('duration', 0)
                thumbnail = next_song_data.get('thumbnail', '')
                
                # Create song with bot as requester
                autoplay_song = Song(url, title, duration, thumbnail, self.guild.me)
                
                # Set as current and add to history
                self.current = autoplay_song
                self.history.append(autoplay_song)
                
                # Play the song
                audio_source = discord.FFmpegPCMAudio(autoplay_song.url, **FFMPEG_OPTIONS)
                self.voice_client.play(
                    audio_source,
                    after=lambda e: asyncio.run_coroutine_threadsafe(self.on_song_end(e), self.loop)
                )
                
                # Send autoplay embed notification
                embed = discord.Embed(
                    title="🎵 AutoPlay",
                    description=f"Now playing: **{autoplay_song.title}**",
                    color=discord.Color.purple()
                )
                embed.set_thumbnail(url=autoplay_song.thumbnail)
                embed.add_field(name="Duration", value=autoplay_song.format_duration())
                await self.channel.send(embed=embed)
        
        except Exception as e:
            print(f"Autoplay error: {e}")
            self.current = None

    async def send_now_playing(self):
        """Send a 'Now Playing' embed message to the channel"""
        if not self.current:
            return
        
        embed = discord.Embed(
            title="🎵 Now Playing",
            description=f"**{self.current.title}**",
            color=discord.Color.green()
        )
        embed.set_thumbnail(url=self.current.thumbnail)
        embed.add_field(name="Duration", value=self.current.format_duration(), inline=True)
        embed.add_field(name="Requested by", value=self.current.requester.mention, inline=True)
        
        if len(self.queue) > 0:
            embed.add_field(name="Up Next", value=self.queue[0].title, inline=False)
        
        await self.channel.send(embed=embed)


class Music(commands.Cog):
    """
    Music cog with all music-related commands
    
    This cog handles all music playback functionality including:
    - Playing songs from multiple sources
    - Queue management
    - Playback controls (pause, resume, skip)
    - History and previous song playback
    """
    
    def __init__(self, bot):
        """
        Initialize the Music cog
        
        Args:
            bot: Discord bot instance
        """
        self.bot = bot
        self.players = {}  # Dictionary: Guild ID -> MusicPlayer

    def get_player(self, ctx) -> MusicPlayer:
        """
        Get or create a music player for the guild
        
        Args:
            ctx: Discord application context
            
        Returns:
            MusicPlayer instance for the guild
        """
        if ctx.guild.id not in self.players:
            self.players[ctx.guild.id] = MusicPlayer(ctx)
        
        return self.players[ctx.guild.id]

    @slash_command(name="play", description="Play a song from YouTube, Spotify, or JioSaavn")
    async def play(
        self, 
        ctx: discord.ApplicationContext,
        query: Option(str, "Song name or URL (YouTube/Spotify/JioSaavn)", required=True)
    ):
        """
        Play a song or add it to the queue
        
        Handles:
        - YouTube URLs and search queries
        - Spotify track URLs (searches on YouTube)
        - JioSaavn track URLs (searches on YouTube)
        
        If nothing is playing, starts immediately.
        If something is playing, adds to queue.
        """
        await ctx.defer()  # Defer response since fetching song info takes time
        
        # Check if user is in a voice channel
        if not ctx.author.voice:
            return await ctx.respond("❌ You need to be in a voice channel to use this command!")
        
        player = self.get_player(ctx)
        
        # Connect to voice channel if not already connected
        if not player.voice_client or not player.voice_client.is_connected():
            player.voice_client = await ctx.author.voice.channel.connect()
        
        # Move to user's channel if in a different one
        if player.voice_client.channel != ctx.author.voice.channel:
            await player.voice_client.move_to(ctx.author.voice.channel)
        
        try:
            # Create song from query (this handles all URL types and searches)
            song = await Song.from_query(query, ctx.author)
            
            # If nothing is playing, start immediately
            if not player.voice_client.is_playing() and not player.voice_client.is_paused():
                player.current = song
                player.history.append(song)
                
                # Create audio source and play
                audio_source = discord.FFmpegPCMAudio(song.url, **FFMPEG_OPTIONS)
                player.voice_client.play(
                    audio_source,
                    after=lambda e: asyncio.run_coroutine_threadsafe(player.on_song_end(e), player.loop)
                )
                
                # Send now playing embed
                embed = discord.Embed(
                    title="🎵 Now Playing",
                    description=f"**{song.title}**",
                    color=discord.Color.green()
                )
                embed.set_thumbnail(url=song.thumbnail)
                embed.add_field(name="Duration", value=song.format_duration(), inline=True)
                embed.add_field(name="Requested by", value=song.requester.mention, inline=True)
                
                await ctx.respond(embed=embed)
            else:
                # Add to queue
                await player.add_to_queue(song)
                
                # Send added to queue embed
                embed = discord.Embed(
                    title="➕ Added to Queue",
                    description=f"**{song.title}**",
                    color=discord.Color.blue()
                )
                embed.set_thumbnail(url=song.thumbnail)
                embed.add_field(name="Position in Queue", value=f"#{len(player.queue)}", inline=True)
                embed.add_field(name="Duration", value=song.format_duration(), inline=True)
                
                await ctx.respond(embed=embed)
        
        except Exception as e:
            await ctx.respond(f"❌ An error occurred while trying to play: {str(e)}")

    @slash_command(name="pause", description="Pause the current song")
    async def pause(self, ctx: discord.ApplicationContext):
        """
        Pause the currently playing track
        
        If already paused or nothing is playing, informs the user.
        """
        player = self.get_player(ctx)
        
        # Check if bot is connected
        if not player.voice_client or not player.voice_client.is_connected():
            return await ctx.respond("❌ I'm not connected to a voice channel!", ephemeral=True)
        
        # Check if already paused
        if player.voice_client.is_paused():
            return await ctx.respond("⏸️ The song is already paused!", ephemeral=True)
        
        # Check if anything is playing
        if not player.voice_client.is_playing():
            return await ctx.respond("❌ Nothing is currently playing!", ephemeral=True)
        
        # Pause playback
        player.voice_client.pause()
        await ctx.respond("⏸️ Paused the current song.")

    @slash_command(name="resume", description="Resume the paused song")
    async def resume(self, ctx: discord.ApplicationContext):
        """
        Resume the currently paused track
        
        If not paused, informs the user.
        """
        player = self.get_player(ctx)
        
        # Check if bot is connected
        if not player.voice_client or not player.voice_client.is_connected():
            return await ctx.respond("❌ I'm not connected to a voice channel!", ephemeral=True)
        
        # Check if actually paused
        if not player.voice_client.is_paused():
            return await ctx.respond("▶️ The song is not paused!", ephemeral=True)
        
        # Resume playback
        player.voice_client.resume()
        await ctx.respond("▶️ Resumed the song.")

    @slash_command(name="skip", description="Skip to the next song")
    async def skip(self, ctx: discord.ApplicationContext):
        """
        Skip the currently playing song
        
        Stops the current song, which triggers the after callback
        to automatically play the next song in queue.
        """
        player = self.get_player(ctx)
        
        # Check if bot is connected
        if not player.voice_client or not player.voice_client.is_connected():
            return await ctx.respond("❌ I'm not connected to a voice channel!", ephemeral=True)
        
        # Check if anything is playing
        if not player.voice_client.is_playing() and not player.voice_client.is_paused():
            return await ctx.respond("❌ Nothing is currently playing!", ephemeral=True)
        
        # Stop current song (this triggers the after callback which plays next)
        player.voice_client.stop()
        await ctx.respond("⏭️ Skipped the current song.")

    @slash_command(name="previous", description="Play the previous song")
    async def previous(self, ctx: discord.ApplicationContext):
        """
        Play the previous song from history
        
        Manages the history stack to go back to the previous track.
        The current song is moved back to the front of the queue.
        """
        player = self.get_player(ctx)
        
        # Check if bot is connected
        if not player.voice_client or not player.voice_client.is_connected():
            return await ctx.respond("❌ I'm not connected to a voice channel!", ephemeral=True)
        
        # Need at least 2 songs in history to go back
        if len(player.history) < 2:
            return await ctx.respond("❌ No previous song in history!", ephemeral=True)
        
        # Remove current song from history
        if player.current:
            player.history.pop()
        
        # Get previous song
        previous_song = player.history.pop()
        
        # Add current song back to front of queue if it exists
        if player.current:
            player.queue.insert(0, player.current)
        
        # Set previous as current and play
        player.current = previous_song
        player.history.append(previous_song)
        
        # Create audio source
        audio_source = discord.FFmpegPCMAudio(previous_song.url, **FFMPEG_OPTIONS)
        
        # Stop current playback if any
        if player.voice_client.is_playing() or player.voice_client.is_paused():
            player.voice_client.stop()
        
        # Play previous song
        player.voice_client.play(
            audio_source,
            after=lambda e: asyncio.run_coroutine_threadsafe(player.on_song_end(e), player.loop)
        )
        
        # Send embed
        embed = discord.Embed(
            title="⏮️ Playing Previous",
            description=f"**{previous_song.title}**",
            color=discord.Color.orange()
        )
        embed.set_thumbnail(url=previous_song.thumbnail)
        
        await ctx.respond(embed=embed)

    @slash_command(name="stop", description="Stop music and clear the queue")
    async def stop(self, ctx: discord.ApplicationContext):
        """
        Stop playing music and disconnect from voice channel
        
        Clears the entire queue and stops all playback.
        """
        player = self.get_player(ctx)
        
        # Check if bot is connected
        if not player.voice_client or not player.voice_client.is_connected():
            return await ctx.respond("❌ I'm not connected to a voice channel!", ephemeral=True)
        
        # Clear queue and stop
        player.queue.clear()
        player.current = None
        
        # Stop playback if active
        if player.voice_client.is_playing() or player.voice_client.is_paused():
            player.voice_client.stop()
        
        # Disconnect from voice channel
        await player.voice_client.disconnect()
        await ctx.respond("⏹️ Stopped playing and disconnected.")

    @slash_command(name="queue", description="Display the current song queue")
    async def queue(self, ctx: discord.ApplicationContext):
        """
        Display the current queue with now playing and upcoming songs
        
        Shows up to 10 upcoming songs in the queue.
        """
        player = self.get_player(ctx)
        
        # Check if there's anything to show
        if not player.current and len(player.queue) == 0:
            return await ctx.respond("❌ The queue is empty!", ephemeral=True)
        
        # Create queue embed
        embed = discord.Embed(
            title="🎵 Music Queue",
            color=discord.Color.blue()
        )
        
        # Show current song
        if player.current:
            embed.add_field(
                name="Now Playing",
                value=f"**{player.current.title}** ({player.current.format_duration()})\nRequested by: {player.current.requester.mention}",
                inline=False
            )
        
        # Show upcoming songs
        if len(player.queue) > 0:
            queue_text = ""
            for i, song in enumerate(player.queue[:10], 1):  # Show first 10
                queue_text += f"`{i}.` **{song.title}** ({song.format_duration()})\n"
            
            if len(player.queue) > 10:
                queue_text += f"\n*...and {len(player.queue) - 10} more*"
            
            embed.add_field(name="Up Next", value=queue_text, inline=False)
        else:
            embed.add_field(name="Up Next", value="*Queue is empty*", inline=False)
        
        # Add footer with total count
        embed.set_footer(text=f"Total songs in queue: {len(player.queue)}")
        
        await ctx.respond(embed=embed)

    @slash_command(name="next", description="Skip to the next song (alias for /skip)")
    async def next_song(self, ctx: discord.ApplicationContext):
        """
        Alias for the skip command
        
        Some users prefer /next over /skip, so we provide both.
        """
        await self.skip(ctx)


def setup(bot):
    """
    Setup function to add this cog to the bot
    
    This is called by bot.load_extension()
    """
    bot.add_cog(Music(bot))
