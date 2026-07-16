import sys
import serial
import serial.tools.list_ports
import numpy as np
import pygame
import time
import os
import glob
import random
from pydub import AudioSegment
from cobs import cobs
import tempfile

# Configuration
N_BANDS = 80
FPS = 60
FFT_SIZE = 512

def get_playlist():
    extensions = ('*.mp3', '*.mp4', '*.wav', '*.m4a', '*.ogg')
    files = []
    for ext in extensions:
        files.extend(glob.glob(os.path.join("sounds", ext)))
    # Sort files so the dropdown menu looks organized
    files.sort(key=lambda x: os.path.basename(x).lower())
    return files

def generate_spectrum_matrix(fft_data):
    matrix = bytearray(64)
    for i in range(8):
        for j in range(8):
            height = int(fft_data[8 * i + j])
            for k in range(8):
                if height > k:
                    matrix[8 * (7 - k) + i] |= (0b10000000 >> j)
    return matrix

def load_fonts():
    # Force use of Noto Sans Japanese as requested
    font_path = "fonts/NotoSansJP-Regular.otf"
    
    try:
        if os.path.exists(font_path):
            title_font = pygame.font.Font(font_path, 72)
            ui_font = pygame.font.Font(font_path, 48)
            hint_font = pygame.font.Font(font_path, 36)
        else:
            fallback = ["hiraginosans", "osaka", "sans-serif"]
            title_font = pygame.font.SysFont(fallback, 72)
            ui_font = pygame.font.SysFont(fallback, 48)
            hint_font = pygame.font.SysFont(fallback, 36)
    except:
        title_font = pygame.font.Font(None, 72)
        ui_font = pygame.font.Font(None, 48)
        hint_font = pygame.font.Font(None, 36)
        
    return title_font, ui_font, hint_font

def main():
    # 1. Connect to Serial Port
    ports = serial.tools.list_ports.comports()
    arduino_port = None
    for port in ports:
        desc = port.description.lower()
        dev = port.device.lower()
        if 'usb' in dev or 'usb' in desc or 'stlink' in desc or 'arduino' in desc:
            arduino_port = port.device
            break
    
    ser = None
    if arduino_port:
        try:
            ser = serial.Serial(arduino_port, 115200, timeout=1)
            print(f"Connected to {arduino_port}")
        except Exception as e:
            print(f"Failed to connect to {arduino_port}: {e}")
    else:
        print("No serial device found. Running without LED cube.")

    os.environ['SDL_VIDEO_MAC_ALLOW_WORKSPACE_VIRTUAL_RESOLUTION'] = '1'
    os.environ['SDL_WINDOW_ALLOW_HIGHDPI'] = '1'

    # 2. Initialize Pygame and Mixer
    pygame.init()
    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=1024)
    
    # Updated resolution to 2160 x 1920
    width, height = 2160, 1920
    # Add RESIZABLE flag so user can resize the window if it overflows the screen
    screen = pygame.display.set_mode((width, height), pygame.RESIZABLE)
    pygame.display.set_caption("LEDCUBE.app")
    clock = pygame.time.Clock()
    
    title_font, ui_font, hint_font = load_fonts()

    # 3. Setup Playlist
    playlist = get_playlist()
    if not playlist:
        print("No audio/video files found in 'sounds' directory. Please add some!")
        return
        
    playlist_index = 0
    temp_wav_path = os.path.join(tempfile.gettempdir(), "fft_temp_playback.wav")
    running = True

    while running:
        current_file = playlist[playlist_index]
        song_name = os.path.basename(current_file)
        
        # UI: Show Loading Screen
        bg_color = (12, 15, 25) # Blackish navy
        screen.fill(bg_color)
        loading_text = title_font.render(f"Loading: {song_name}...", True, (150, 150, 150))
        screen.blit(loading_text, (100, height // 2 - 50))
        pygame.display.flip()
        
        print(f"Loading {current_file}...")

        try:
            audio_segment = AudioSegment.from_file(current_file)
        except Exception as e:
            print(f"Failed to load {current_file}: {e}")
            playlist_index = (playlist_index + 1) % len(playlist)
            if not running: break
            continue

        sample_rate = 44100
        audio_segment_mono = audio_segment.set_channels(1).set_frame_rate(sample_rate)
        audio_data = np.array(audio_segment_mono.get_array_of_samples(), dtype=np.float32)
        
        if len(audio_data) > 0:
            max_val = np.max(np.abs(audio_data))
            if max_val > 0:
                audio_data = (audio_data / max_val) * 0.8
                
        audio_segment.export(temp_wav_path, format="wav")
        pygame.mixer.music.load(temp_wav_path)
        
        total_duration_sec = len(audio_data) / sample_rate
        
        # Start playback at 0.0 seconds
        start_offset_sec = 0.0
        pygame.mixer.music.play(0, start_offset_sec)
        playback_start_ticks = pygame.time.get_ticks()

        window = np.hanning(FFT_SIZE)
        time.sleep(0.1)

        fft_smoothed = np.zeros(N_BANDS)
        
        # State variables for UI controls
        skip_song = False
        dropdown_open = False
        target_song_index = None
        is_dragging_seek = False
        dropdown_scroll_y = 0

        # Calculate dynamic positions (in case window is resized)
        cur_width, cur_height = screen.get_size()
        
        while running and (pygame.mixer.music.get_busy() or not skip_song):
            if not pygame.mixer.music.get_busy():
                break # Natural end of song

            cur_width, cur_height = screen.get_size()
            mouse_x, mouse_y = pygame.mouse.get_pos()
            mouse_clicked = False
            
            # Dynamic UI sizing
            seek_bar_width = cur_width - 200
            seek_bar_x = 100
            seek_bar_y = cur_height - 150
            seek_bar_height = 16
            dropdown_rect = pygame.Rect(100, 100, min(800, cur_width - 200), 80)
            
            seek_rect = pygame.Rect(seek_bar_x, seek_bar_y - 30, seek_bar_width, 80)
            
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.MOUSEBUTTONDOWN:
                    if event.button == 1:
                        mouse_clicked = True
                        if seek_rect.collidepoint(mouse_x, mouse_y) and not dropdown_open:
                            is_dragging_seek = True
                elif event.type == pygame.MOUSEBUTTONUP:
                    if event.button == 1:
                        if is_dragging_seek:
                            is_dragging_seek = False
                            click_ratio = max(0.0, min(1.0, (mouse_x - seek_bar_x) / seek_bar_width))
                            start_offset_sec = total_duration_sec * click_ratio
                            pygame.mixer.music.play(0, start_offset_sec)
                            playback_start_ticks = pygame.time.get_ticks()
                elif event.type == pygame.MOUSEWHEEL:
                    if dropdown_open:
                        dropdown_scroll_y -= event.y * 40
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_RIGHT, pygame.K_SPACE, pygame.K_RETURN):
                        skip_song = True
            
            if not running or skip_song:
                break
                
            dropdown_rect = pygame.Rect(100, 100, min(800, cur_width - 200), 80)
            item_height = 80
            max_dropdown_height = cur_height - 300
            total_list_height = item_height * len(playlist)
            list_rect_height = min(max_dropdown_height, total_list_height)
            list_rect = pygame.Rect(100, 190, min(800, cur_width - 200), list_rect_height)
            
            # Clamp scroll
            max_scroll = max(0, total_list_height - list_rect_height)
            dropdown_scroll_y = max(0, min(dropdown_scroll_y, max_scroll))
            
            # 1. Dropdown Interaction Logic
            if dropdown_open:
                if mouse_clicked:
                    if list_rect.collidepoint(mouse_x, mouse_y):
                        click_y = mouse_y - list_rect.y + dropdown_scroll_y
                        idx = click_y // item_height
                        if 0 <= idx < len(playlist):
                            target_song_index = idx
                            skip_song = True
                            dropdown_open = False
                    elif dropdown_rect.collidepoint(mouse_x, mouse_y):
                        dropdown_open = False
                    else:
                        dropdown_open = False
            else:
                if mouse_clicked and dropdown_rect.collidepoint(mouse_x, mouse_y):
                    dropdown_open = True
            
            if target_song_index is not None:
                playlist_index = target_song_index
                break
            
            screen.fill(bg_color)
            
            # 3. Audio Timing and Synchronized FFT indexing
            if is_dragging_seek:
                click_ratio = max(0.0, min(1.0, (mouse_x - seek_bar_x) / seek_bar_width))
                current_time_sec = total_duration_sec * click_ratio
            else:
                elapsed_time_sec = (pygame.time.get_ticks() - playback_start_ticks) / 1000.0
                current_time_sec = start_offset_sec + elapsed_time_sec
                
            if current_time_sec >= total_duration_sec and not is_dragging_seek:
                break
                
            current_idx = int(current_time_sec * sample_rate)
            
            # 4. FFT Processing
            if current_idx >= FFT_SIZE and current_idx < len(audio_data):
                fft_chunk = audio_data[current_idx - FFT_SIZE:current_idx]
                fft_result = np.fft.rfft(fft_chunk * window)
                magnitudes = np.abs(fft_result) / FFT_SIZE
                
                for i in range(min(N_BANDS, len(magnitudes))):
                    freq_boost = 1.0 + (i / N_BANDS) * 5.0
                    val = np.log10(1.0 + magnitudes[i] * 500.0 * freq_boost) * 4.0
                    val = min(val, 8.0)
                    
                    fft_smoothed[i] *= 0.8
                    if fft_smoothed[i] < val:
                        fft_smoothed[i] = val

            # 5. Serial Update
            matrix = generate_spectrum_matrix(fft_smoothed)
            if ser and ser.is_open:
                try:
                    ser.write(cobs.encode(matrix) + b'\x00')
                except serial.SerialTimeoutException:
                    pass
                except Exception as e:
                    print("Serial write error:", e)

            # 6. Draw UI Elements
            
            # Render visualizer bars (Dynamic width to prevent cutoff)
            available_width = cur_width * 0.9 # Use 90% of screen width
            bar_total_area = available_width / N_BANDS
            bar_width = max(2, int(bar_total_area * 0.75))
            margin = max(1, int(bar_total_area * 0.25))
            
            max_bar_height = cur_height // 2
            graph_width = (bar_width + margin) * N_BANDS
            graph_x = (cur_width - graph_width) // 2
            
            for i in range(N_BANDS):
                val = fft_smoothed[i]
                if val > 0.05:
                    bar_height = max(int(val * (max_bar_height / 8)), 4)
                    bar_height = min(bar_height, max_bar_height)
                    
                    rect_x = graph_x + i * (bar_width + margin)
                    rect_y = seek_bar_y - 80 - bar_height
                    pygame.draw.rect(screen, (240, 240, 245), (rect_x, rect_y, bar_width, bar_height))
                    
            # Render Seek Bar
            pygame.draw.rect(screen, (80, 80, 90), (seek_bar_x, seek_bar_y, seek_bar_width, seek_bar_height), border_radius=8)
            progress_width = seek_bar_width * (current_time_sec / total_duration_sec) if total_duration_sec > 0 else 0
            pygame.draw.rect(screen, (200, 200, 210), (seek_bar_x, seek_bar_y, progress_width, seek_bar_height), border_radius=8)
            
            # Render Playhead
            playhead_x = seek_bar_x + progress_width
            pygame.draw.circle(screen, (255, 255, 255), (int(playhead_x), seek_bar_y + seek_bar_height // 2), 20)
            
            # Format time text
            def format_time(sec):
                m = int(sec) // 60
                s = int(sec) % 60
                return f"{m}:{s:02d}"
            
            time_text = hint_font.render(f"{format_time(current_time_sec)} / {format_time(total_duration_sec)}", True, (150, 150, 160))
            screen.blit(time_text, (seek_bar_x, seek_bar_y + 40))
            
            # Render Song Title
            # Ensure it renders below dropdown so dropdown floats on top if open
            if not dropdown_open:
                title_surf = title_font.render(song_name, True, (255, 255, 255))
                screen.blit(title_surf, (100, 200))

            # Render Dropdown
            pygame.draw.rect(screen, (40, 45, 60), dropdown_rect, border_radius=12)
            dropdown_text = ui_font.render("曲を選択する ▼", True, (255, 255, 255))
            text_w, text_h = dropdown_text.get_size()
            text_y = dropdown_rect.y + (dropdown_rect.height - text_h) // 2
            screen.blit(dropdown_text, (dropdown_rect.x + 30, text_y))
            
            if dropdown_open:
                pygame.draw.rect(screen, (50, 55, 70), list_rect, border_radius=12)
                
                original_clip = screen.get_clip()
                screen.set_clip(list_rect)
                
                for i, file_path in enumerate(playlist):
                    y_pos = list_rect.y + i * item_height - dropdown_scroll_y
                    
                    if y_pos + item_height < list_rect.y or y_pos > list_rect.y + list_rect.height:
                        continue
                        
                    item_rect = pygame.Rect(list_rect.x, y_pos, list_rect.width, item_height)
                    
                    if item_rect.collidepoint(mouse_x, mouse_y):
                        pygame.draw.rect(screen, (70, 75, 90), item_rect, border_radius=12)
                        
                    name = os.path.basename(file_path)
                    display_name = os.path.splitext(name)[0] # Hide extension for cleaner UI
                    color = (255, 255, 255) if i != playlist_index else (100, 200, 255)
                    text_surf = ui_font.render(display_name, True, color)
                    
                    text_w, text_h = text_surf.get_size()
                    max_text_width = list_rect.width - 60
                    
                    text_x = item_rect.x + 30
                    text_y = item_rect.y + (item_height - text_h) // 2
                    
                    screen.blit(text_surf, (text_x, text_y), pygame.Rect(0, 0, max_text_width, text_h))
                
                screen.set_clip(original_clip)

            pygame.display.flip()
            clock.tick(FPS)
            
        if target_song_index is None:
            # Advance normally or skipped via keyboard
            playlist_index = (playlist_index + 1) % len(playlist)

    # Cleanup
    pygame.mixer.music.stop()
    pygame.quit()
    if ser:
        ser.close()
    
    try:
        if os.path.exists(temp_wav_path):
            os.remove(temp_wav_path)
    except:
        pass

if __name__ == '__main__':
    main()
