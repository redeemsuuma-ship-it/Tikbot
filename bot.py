#!/usr/bin/env python3
import os
import logging
import asyncio
import signal
import sys
import subprocess
import json
import re
from telegram import Update, InputFile
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.request import HTTPXRequest
from urllib.parse import urlparse
import shutil
import time

# Bot configuration - CHANGE THIS TO YOUR BOT TOKEN
BOT_TOKEN = os.environ.get('BOT_TOKEN', "BOT_TOKEN")

# Render/Cloud-specific paths
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_DIR = os.path.join(BASE_DIR, 'downloads')
LOG_DIR = os.path.join(BASE_DIR, 'logs')

# Ensure directories exist
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

# Set up logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, 'tiktok_bot.log')),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

class TikTokDownloader:
    def __init__(self):
        self.temp_dir = TEMP_DIR
        logger.info(f"TikTok bot temp directory: {self.temp_dir}")
    
    def check_ytdlp(self):
        """Check if yt-dlp is installed"""
        try:
            result = subprocess.run(['yt-dlp', '--version'], 
                                  capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                version = result.stdout.strip()
                logger.info(f"✅ yt-dlp available: {version}")
                return True, version
            return False, None
        except Exception as e:
            logger.error(f"yt-dlp check error: {e}")
            return False, None
    
    def is_tiktok_url(self, url):
        """Check if URL is from TikTok"""
        try:
            parsed = urlparse(url.lower())
            domain = parsed.netloc.lower()
            
            tiktok_domains = [
                'tiktok.com', 'www.tiktok.com', 'm.tiktok.com',
                'vm.tiktok.com', 'vt.tiktok.com'
            ]
            
            return any(d in domain for d in tiktok_domains)
        except Exception as e:
            logger.error(f"URL parsing error: {e}")
            return False
    
    async def get_tiktok_info(self, url):
        """Get TikTok video info"""
        try:
            cmd = [
                'yt-dlp',
                '--dump-json',
                '--no-download',
                '--no-warnings',
                '--user-agent', 'Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X)',
                url
            ]
            
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
                
                if process.returncode == 0 and stdout:
                    info = json.loads(stdout.decode())
                    return {
                        'title': info.get('title', 'TikTok Video')[:80],
                        'uploader': info.get('uploader', 'Unknown'),
                        'duration': info.get('duration', 0),
                        'description': info.get('description', '')[:100]
                    }
            except asyncio.TimeoutError:
                logger.warning("Info fetch timeout")
                process.kill()
            except json.JSONDecodeError:
                logger.warning("Invalid JSON response")
            
            return None
        except Exception as e:
            logger.error(f"Info error: {e}")
            return None
    
    async def download_tiktok(self, url):
        """Download TikTok video"""
        try:
            timestamp = int(time.time())
            output_file = os.path.join(self.temp_dir, f"tiktok_{timestamp}.%(ext)s")
            
            # yt-dlp command optimized for TikTok
            cmd = [
                'yt-dlp',
                '--format', 'best[filesize<50M]/worst[filesize<50M]/best',
                '--output', output_file,
                '--no-playlist',
                '--write-info-json',
                '--no-warnings',
                '--user-agent', 'Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X)',
                '--add-header', 'Accept:text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                '--add-header', 'Accept-Language:en-us,en;q=0.5',
                '--extractor-retries', '3',
                '--retries', '3',
                url
            ]
            
            logger.info(f"Downloading TikTok: {url}")
            
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
            except asyncio.TimeoutError:
                logger.error("Download timeout")
                process.kill()
                return None, "Download timeout - try again", 0
            
            if process.returncode == 0:
                # Find downloaded file
                files = [f for f in os.listdir(self.temp_dir) 
                        if f.startswith(f"tiktok_{timestamp}") 
                        and not f.endswith('.info.json')]
                
                if files:
                    file_path = os.path.join(self.temp_dir, files[0])
                    
                    if os.path.exists(file_path) and os.path.getsize(file_path) > 1024:
                        file_size = os.path.getsize(file_path) / (1024 * 1024)
                        
                        # Get title from info file
                        title = "TikTok Video"
                        info_file = os.path.join(self.temp_dir, f"tiktok_{timestamp}.info.json")
                        if os.path.exists(info_file):
                            try:
                                with open(info_file, 'r', encoding='utf-8') as f:
                                    info = json.load(f)
                                    title = info.get('title', title)[:80]
                                os.remove(info_file)
                            except Exception as e:
                                logger.warning(f"Info file error: {e}")
                        
                        logger.info(f"✅ TikTok downloaded: {file_size:.1f}MB")
                        return file_path, title, file_size
                
                return None, "No files generated", 0
            else:
                error = stderr.decode().strip() if stderr else "Unknown error"
                logger.error(f"Download failed: {error}")
                
                # Parse common TikTok errors
                if "Video is unavailable" in error:
                    return None, "TikTok video is unavailable", 0
                elif "Private video" in error:
                    return None, "TikTok video is private", 0
                elif "Sign in to confirm" in error:
                    return None, "Age-restricted TikTok", 0
                elif "403" in error or "Forbidden" in error:
                    return None, "TikTok access forbidden", 0
                elif "404" in error or "not found" in error:
                    return None, "TikTok video not found", 0
                else:
                    return None, f"TikTok error: {error[:100]}", 0
        
        except Exception as e:
            logger.error(f"Download error: {e}")
            return None, f"Error: {str(e)[:100]}", 0
    
    def cleanup_files(self):
        """Clean old files"""
        try:
            current_time = time.time()
            cleaned = 0
            
            for filename in os.listdir(self.temp_dir):
                filepath = os.path.join(self.temp_dir, filename)
                if os.path.isfile(filepath):
                    age = current_time - os.path.getmtime(filepath)
                    if age > 1800:  # 30 minutes
                        os.remove(filepath)
                        cleaned += 1
            
            if cleaned > 0:
                logger.info(f"Cleaned {cleaned} old files")
        except Exception as e:
            logger.error(f"Cleanup error: {e}")

# Global downloader instance
downloader = None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Welcome message"""
    global downloader
    
    if not downloader:
        downloader = TikTokDownloader()
    
    has_ytdlp, version = downloader.check_ytdlp()
    
    if has_ytdlp:
        welcome = f"""
🎵 **TikTok Video Downloader** 🎬

✅ **yt-dlp {version} ready!**
☁️ **Cloud-hosted & optimized**

**How to use:**
Just send me any TikTok link!

**Supported TikTok formats:**
• tiktok.com/@user/video/...
• vm.tiktok.com/...
• vt.tiktok.com/...

**Features:**
🎥 High quality videos
💾 Max 50MB file size
🧹 Auto cleanup
📊 Video info preview

**Commands:**
/help - Show help
/status - Check bot status

Ready for TikToks! 🚀
        """
    else:
        welcome = """
🎵 **TikTok Video Downloader** 🎬

❌ **yt-dlp not available!**

The bot is currently unavailable due to missing dependencies.
Please try again later or contact the administrator.
        """
    
    await update.message.reply_text(welcome)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle TikTok URLs"""
    global downloader
    
    if not downloader:
        downloader = TikTokDownloader()
    
    # Check yt-dlp
    has_ytdlp, _ = downloader.check_ytdlp()
    if not has_ytdlp:
        await update.message.reply_text(
            "❌ **yt-dlp not available!**\n\n"
            "The service is temporarily unavailable. Please try again later."
        )
        return
    
    url = update.message.text.strip()
    
    # Check if TikTok URL
    if not downloader.is_tiktok_url(url):
        await update.message.reply_text(
            "❌ **Not a TikTok URL!**\n\n"
            "Send me TikTok links like:\n"
            "• tiktok.com/@user/video/...\n"
            "• vm.tiktok.com/...\n"
            "• vt.tiktok.com/..."
        )
        return
    
    # Clean old files
    downloader.cleanup_files()
    
    status_msg = await update.message.reply_text("⏳ **Getting TikTok info...**")
    
    try:
        # Get TikTok info
        info = await downloader.get_tiktok_info(url)
        
        if info:
            duration = ""
            if info.get('duration'):
                mins, secs = divmod(info['duration'], 60)
                duration = f" ({int(mins)}:{int(secs):02d})"
            
            await status_msg.edit_text(
                f"🎵 **{info['title']}**{duration}\n"
                f"👤 @{info['uploader']}\n\n"
                f"⬇️ **Downloading TikTok...**"
            )
        else:
            await status_msg.edit_text("⬇️ **Downloading TikTok...**")
        
        # Download TikTok
        file_path, title, file_size = await downloader.download_tiktok(url)
        
        if file_path and os.path.exists(file_path):
            if 0.1 <= file_size <= 50:
                await status_msg.edit_text("📤 **Sending TikTok video...**")
                
                try:
                    with open(file_path, 'rb') as video:
                        await update.message.reply_video(
                            video=InputFile(video),
                            caption=f"🎵 **{title}**\n💾 {file_size:.1f} MB\n🎬 TikTok",
                            supports_streaming=True,
                            read_timeout=120,
                            write_timeout=120
                        )
                    
                    await status_msg.delete()
                    logger.info(f"✅ TikTok sent: {file_path}")
                    
                except Exception as e:
                    logger.error(f"Send error: {e}")
                    await status_msg.edit_text(
                        f"❌ **Failed to send video**\n\n"
                        f"File size: {file_size:.1f}MB\n"
                        f"Error: Upload failed"
                    )
                
            elif file_size > 50:
                await status_msg.edit_text(
                    f"❌ **TikTok too large: {file_size:.1f}MB**\n"
                    f"Telegram limit is 50MB"
                )
            else:
                await status_msg.edit_text("❌ **TikTok file too small or corrupted**")
        else:
            error_info = f"\n\n**Error:** {title}" if title else ""
            await status_msg.edit_text(
                f"❌ **TikTok download failed**\n\n"
                f"**Possible reasons:**\n"
                f"• Video is private or deleted\n"
                f"• Region restricted\n"
                f"• TikTok is blocking downloads\n"
                f"• Network issues"
                f"{error_info}"
            )
    
    except Exception as e:
        logger.error(f"Handler error: {e}")
        await status_msg.edit_text(
            f"❌ **Error occurred**\n\n"
            f"Try again or check if TikTok link is valid.\n"
            f"Error: `{str(e)[:50]}`"
        )
    
    finally:
        # Cleanup downloaded file
        try:
            if 'file_path' in locals() and file_path and os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"Cleaned: {file_path}")
        except Exception as e:
            logger.error(f"Cleanup error: {e}")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Help command"""
    global downloader
    
    if not downloader:
        downloader = TikTokDownloader()
    
    has_ytdlp, version = downloader.check_ytdlp()
    
    help_text = f"""
🤖 **TikTok Downloader Help**

**Status:**
{'✅' if has_ytdlp else '❌'} yt-dlp: {'v' + version if has_ytdlp else 'Not available'}
☁️ **Cloud-hosted service**

**Commands:**
/start - Welcome message
/help - This help
/status - Bot status

**Usage:**
1. Copy any TikTok video link
2. Send it to this bot
3. Get the video file!

**Supported TikTok URLs:**
✅ tiktok.com/@username/video/...
✅ vm.tiktok.com/...
✅ vt.tiktok.com/...
✅ www.tiktok.com/...
✅ m.tiktok.com/...

**Features:**
🎥 Downloads TikTok videos
📊 Shows video info
💾 Max 50MB files
🧹 Auto cleanup
☁️ Cloud optimized

**Limits:**
• TikTok videos only
• Max file size: 50MB
• Public videos only

**Note:**
This is a cloud-hosted service with automatic updates and maintenance.
    """
    
    await update.message.reply_text(help_text)

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Status command"""
    global downloader
    
    if not downloader:
        downloader = TikTokDownloader()
    
    has_ytdlp, version = downloader.check_ytdlp()
    
    # Get temp directory stats
    temp_files = 0
    temp_size = 0
    try:
        for f in os.listdir(downloader.temp_dir):
            filepath = os.path.join(downloader.temp_dir, f)
            if os.path.isfile(filepath):
                temp_files += 1
                temp_size += os.path.getsize(filepath)
    except Exception as e:
        logger.error(f"Stats error: {e}")
    
    temp_mb = temp_size / (1024 * 1024)
    
    # Get disk space
    disk_info = "Unknown"
    try:
        usage = shutil.disk_usage(BASE_DIR)
        free_gb = usage.free / (1024 ** 3)
        total_gb = usage.total / (1024 ** 3)
        disk_info = f"{free_gb:.1f}GB free of {total_gb:.1f}GB"
    except Exception as e:
        logger.error(f"Disk stats error: {e}")
    
    status_text = f"""
🤖 **TikTok Bot Status**

**System:**
✅ Bot is running
{'✅' if has_ytdlp else '❌'} yt-dlp: {'v' + version if has_ytdlp else 'Missing'}
☁️ Cloud-hosted service

**Storage:**
💾 Disk: {disk_info}
📁 Temp files: {temp_files} files ({temp_mb:.1f} MB)

**Directories:**
📂 Downloads: `{TEMP_DIR}`
📋 Logs: `{LOG_DIR}`

**Supported:**
🎵 TikTok videos only
💾 Max 50MB file size
🧹 Auto cleanup after 30 minutes

**Performance:**
• Small TikToks (< 10MB): ~15-30 seconds
• Large TikToks (> 20MB): ~30-60 seconds
• Cloud optimization active

**Service Info:**
• Hosted on cloud platform
• Automatic scaling & updates
• 24/7 availability
    """
    
    await update.message.reply_text(status_text)

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the error and send a telegram message to notify the developer."""
    logger.error("Exception while handling an update:", exc_info=context.error)

async def post_init(application: Application) -> None:
    """Post initialization hook."""
    logger.info("Bot post-initialization complete")

async def shutdown(application: Application) -> None:
    """Cleanup on shutdown."""
    logger.info("Bot shutting down...")
    # Cleanup temp files
    try:
        if downloader:
            downloader.cleanup_files()
    except Exception as e:
        logger.error(f"Shutdown cleanup error: {e}")

def main():
    """Main function"""
    global downloader
    
    try:
        # Check for bot token
        if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
            logger.error("❌ No bot token provided!")
            logger.error("Set BOT_TOKEN environment variable or update the code")
            return
        
        # Initialize downloader
        downloader = TikTokDownloader()
        has_ytdlp, version = downloader.check_ytdlp()
        
        logger.info("🎵 TikTok Video Downloader Bot")
        logger.info("=" * 40)
        logger.info(f"📁 Temp: {TEMP_DIR}")
        logger.info(f"📋 Logs: {LOG_DIR}")
        
        if has_ytdlp:
            logger.info(f"✅ yt-dlp v{version} ready!")
        else:
            logger.warning("❌ yt-dlp not available!")
        
        logger.info("🎬 TikTok-only bot starting...")
        
        # Create custom request with longer timeouts
        request = HTTPXRequest(
            connection_pool_size=8,
            read_timeout=30,
            write_timeout=30,
            connect_timeout=10
        )
        
        # Create bot application with custom request
        application = (
            Application.builder()
            .token(BOT_TOKEN)
            .request(request)
            .post_init(post_init)
            .post_shutdown(shutdown)
            .build()
        )
        
        # Add handlers
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("help", help_command))
        application.add_handler(CommandHandler("status", status_command))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
        
        # Add error handler
        application.add_error_handler(error_handler)
        
        logger.info("🚀 Bot ready for TikTok links!")
        
        # Start the bot with webhook for cloud deployment
        port = int(os.environ.get("PORT", 8080))
        webhook_url = os.environ.get("WEBHOOK_URL")
        
        if webhook_url:
            # Webhook mode for cloud deployment
            logger.info(f"Starting webhook mode on port {port}")
            application.run_webhook(
                listen="0.0.0.0",
                port=port,
                webhook_url=webhook_url,
                drop_pending_updates=True
            )
        else:
            # Polling mode for local development
            logger.info("Starting polling mode")
            application.run_polling(
                drop_pending_updates=True,
                allowed_updates=Update.ALL_TYPES
            )
        
    except Exception as e:
        logger.error(f"Bot startup error: {e}")
        raise

if __name__ == "__main__":
    main()