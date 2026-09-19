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
import threading

# Base Directory (Ensures relative paths work regardless of where python is executed from)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Configuration
N_BANDS = 80
FPS = 60
FFT_SIZE = 512

# Global Threading State
fft_smoothed = np.zeros(N_BANDS)
fft_lock = threading.Lock()
app_running = True
current_time_sec_global = 0.0
is_dragging_seek_global = False
live_status_message = ""  # Status message for the live mode UI
live_recv_fps = 0
live_max_level = 0.0
live_serial_sent_count = 0
live_port_name = "未接続"

def get_playlist():
    extensions = ('*.mp3', '*.mp4', '*.wav', '*.m4a', '*.ogg')
    files = []
    sounds_dir = os.path.join(BASE_DIR, "sounds")
    for ext in extensions:
        files.extend(glob.glob(os.path.join(sounds_dir, ext)))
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
    font_path = os.path.join(BASE_DIR, "fonts", "NotoSansJP-Regular.otf")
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


from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import urllib.parse
import subprocess

class CaptureHTTPHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ('/', '/index.html'):
            self.path = '/capture.html'
        return super().do_GET()

    def log_message(self, format, *args):
        # ターミナル出力を静かにする
        pass

http_server_instance = None

def start_http_server(port=8766):
    global http_server_instance
    try:
        http_server_instance = ThreadingHTTPServer(("127.0.0.1", port), CaptureHTTPHandler)
        http_server_instance.serve_forever()
    except Exception as e:
        print(f"HTTP Server note: {e}")

def background_worker(ser, mode_type, audio_data=None, sample_rate=44100):
    global fft_smoothed, app_running, current_time_sec_global, is_dragging_seek_global, live_status_message
    
    if mode_type == 'live':
        import asyncio
        import websockets
        import webbrowser
        
        # Start HTTP Server in background thread if not already running
        http_thread = threading.Thread(target=start_http_server, args=(8766,), daemon=True)
        http_thread.start()
        
        live_status_message = "ブラウザでキャプチャページを開いています..."
        
        def run_server():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            last_send_time = 0
            
            async def handler(websocket):
                nonlocal last_send_time
                global live_status_message, live_recv_fps, live_max_level, live_serial_sent_count
                live_status_message = "ブラウザと接続完了！音声を受信中..."
                frame_count = 0
                last_fps_check = time.time()
                try:
                    async for message in websocket:
                        if not app_running:
                            break
                        
                        if len(message) == N_BANDS * 4:
                            bands = np.frombuffer(message, dtype=np.float32)
                            live_max_level = float(np.max(bands))
                            frame_count += 1
                            now = time.time()
                            if now - last_fps_check >= 1.0:
                                live_recv_fps = frame_count
                                frame_count = 0
                                last_fps_check = now

                            with fft_lock:
                                for i in range(N_BANDS):
                                    fft_smoothed[i] = bands[i]
                            
                            # 60FPS に制限してシリアル送信
                            if now - last_send_time >= 1.0 / 60.0:
                                last_send_time = now
                                with fft_lock:
                                    current_fft = np.copy(fft_smoothed)
                                matrix = generate_spectrum_matrix(current_fft)
                                if ser and ser.is_open:
                                    try:
                                        ser.write(cobs.encode(matrix) + b'\x00')
                                        live_serial_sent_count += 1
                                    except Exception:
                                        pass
                except Exception as e:
                    pass
                finally:
                    with fft_lock:
                        fft_smoothed.fill(0)
                    live_recv_fps = 0
                    live_max_level = 0.0
                    live_status_message = "ブラウザとの接続が切れました。"

            async def main_loop():
                # Start websocket server
                async with websockets.serve(handler, "127.0.0.1", 8765):
                    capture_url = "http://127.0.0.1:8766/"
                    print(f"Opening capture page: {capture_url}")
                    try:
                        webbrowser.open(capture_url)
                    except Exception:
                        try:
                            subprocess.run(["open", capture_url])
                        except Exception:
                            pass
                    
                    while app_running:
                        await asyncio.sleep(0.1)

            try:
                loop.run_until_complete(main_loop())
            except Exception as e:
                live_status_message = f"サーバーエラー: {e}"
                print(f"WebSocket Server Error: {e}")
                
        run_server()
def show_startup_menu(screen, title_font, ui_font, hint_font):
    bg_color = (12, 15, 25)
    width, height = screen.get_size()
    
    btn_width = 1000
    btn_height = 120
    
    btn1_rect = pygame.Rect((width - btn_width)//2, height//2 - 150, btn_width, btn_height)
    btn2_rect = pygame.Rect((width - btn_width)//2, height//2 + 50, btn_width, btn_height)
    
    clock = pygame.time.Clock()
    
    while True:
        screen.fill(bg_color)
        mouse_x, mouse_y = pygame.mouse.get_pos()
        mouse_clicked = False
        
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return 'quit'
            elif event.type == pygame.VIDEORESIZE:
                # Handle resize in menu
                width, height = event.size
                btn1_rect = pygame.Rect((width - btn_width)//2, height//2 - 150, btn_width, btn_height)
                btn2_rect = pygame.Rect((width - btn_width)//2, height//2 + 50, btn_width, btn_height)
            elif event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1:
                    mouse_clicked = True
                    
        # Title
        title_surf = title_font.render("LEDCUBE.app", True, (255, 255, 255))
        screen.blit(title_surf, ((width - title_surf.get_width())//2, height//2 - 350))
        
        # Btn 1 (Playlist)
        c1 = (70, 75, 90) if btn1_rect.collidepoint(mouse_x, mouse_y) else (50, 55, 70)
        pygame.draw.rect(screen, c1, btn1_rect, border_radius=16)
        text1 = ui_font.render("保存されている曲を再生 (Playlist Mode)", True, (255, 255, 255))
        screen.blit(text1, (btn1_rect.x + (btn_width - text1.get_width())//2, btn1_rect.y + (btn_height - text1.get_height())//2))
        
        if mouse_clicked and btn1_rect.collidepoint(mouse_x, mouse_y):
            return 'playlist'
            
        # Btn 2 (Live Input)
        c2 = (70, 75, 90) if btn2_rect.collidepoint(mouse_x, mouse_y) else (50, 55, 70)
        pygame.draw.rect(screen, c2, btn2_rect, border_radius=16)
        text2 = ui_font.render("流している音声を認識 (ブラウザ経由)", True, (255, 255, 255))
        screen.blit(text2, (btn2_rect.x + (btn_width - text2.get_width())//2, btn2_rect.y + (btn_height - text2.get_height())//2))
        
        if mouse_clicked and btn2_rect.collidepoint(mouse_x, mouse_y):
            return 'live'
            
        pygame.display.flip()
        clock.tick(60)


def find_serial_port():
    ports = serial.tools.list_ports.comports()
    candidates = []
    for port in ports:
        desc = port.description.lower()
        dev = port.device.lower()
        if any(k in dev or k in desc for k in ('usb', 'stlink', 'arduino', 'ch340', 'ftdi', 'cp210', 'uart')):
            candidates.append(port.device)
    # macOS では cu.* を tty.* より優先
    for p in candidates:
        if 'cu.' in p:
            return p
    if candidates:
        return candidates[0]
    return None

def main():
    global app_running, current_time_sec_global, is_dragging_seek_global, fft_smoothed, live_port_name
    
    # 1. Connect to Serial Port
    arduino_port = find_serial_port()
    
    ser = None
    if arduino_port:
        try:
            ser = serial.Serial(arduino_port, 115200, timeout=1)
            live_port_name = arduino_port
            print(f"Connected to {arduino_port}")
        except Exception as e:
            live_port_name = f"接続失敗 ({arduino_port})"
            print(f"Failed to connect to {arduino_port}: {e}")
    else:
        live_port_name = "未接続 (PC画面のみ)"
        print("No serial device found. Running without LED cube.")

    os.environ['SDL_VIDEO_MAC_ALLOW_WORKSPACE_VIRTUAL_RESOLUTION'] = '1'
    os.environ['SDL_WINDOW_ALLOW_HIGHDPI'] = '1'

    pygame.init()
    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=1024)
    
    width, height = 2160, 1920
    screen = pygame.display.set_mode((width, height), pygame.RESIZABLE)
    pygame.display.set_caption("LEDCUBE.app")
    clock = pygame.time.Clock()
    
    title_font, ui_font, hint_font = load_fonts()

    mode = show_startup_menu(screen, title_font, ui_font, hint_font)
    if mode == 'quit':
        app_running = False
        pygame.quit()
        if ser: ser.close()
        return

    bg_color = (12, 15, 25)

    if mode == 'live':
        print("Starting Live Input Mode (Browser)...")
        
        thread = threading.Thread(target=background_worker, args=(ser, 'live'))
        thread.daemon = True
        thread.start()
        
        while app_running:
            cur_width, cur_height = screen.get_size()
            
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    app_running = False
            
            if not app_running:
                break
                
            screen.fill(bg_color)
            
            title_surf = title_font.render("Live Audio (ブラウザキャプチャ)", True, (255, 255, 255))
            screen.blit(title_surf, (100, 130))
            
            status_text = live_status_message if live_status_message else "ブラウザからの接続を待機中..."
            status_color = (100, 255, 120) if "接続完了" in status_text else ((255, 120, 120) if "エラー" in status_text or "切断" in status_text or "切れ" in status_text else (150, 150, 160))
            desc_surf = hint_font.render(f"状態: {status_text}", True, status_color)
            screen.blit(desc_surf, (100, 205))
            
            # リアルタイムテレメトリ表示
            telemetry_text = f"受信: {live_recv_fps} FPS  |  音量レベル: {live_max_level:.1f} / 8.0  |  キューブ: {live_port_name} (送信数: {live_serial_sent_count})"
            telemetry_surf = hint_font.render(telemetry_text, True, (220, 230, 255))
            screen.blit(telemetry_surf, (100, 255))

            url_surf = hint_font.render("ブラウザURL: http://127.0.0.1:8766", True, (100, 180, 255))
            screen.blit(url_surf, (100, 305))
            
            guide_surf = hint_font.render("※ ブラウザで「タブ音声をキャプチャ」または「テスト信号送信」を押してください", True, (170, 175, 190))
            screen.blit(guide_surf, (100, 355))
            
            # Render visualizer bars
            available_width = cur_width * 0.9
            bar_total_area = available_width / N_BANDS
            bar_width = max(2, int(bar_total_area * 0.75))
            margin = max(1, int(bar_total_area * 0.25))
            
            max_bar_height = cur_height // 2
            graph_width = (bar_width + margin) * N_BANDS
            graph_x = (cur_width - graph_width) // 2
            seek_bar_y = cur_height - 150
            
            with fft_lock:
                local_fft = np.copy(fft_smoothed)
                
            for i in range(N_BANDS):
                val = local_fft[i]
                if val > 0.05:
                    bar_height = max(int(val * (max_bar_height / 8)), 4)
                    bar_height = min(bar_height, max_bar_height)
                    
                    rect_x = graph_x + i * (bar_width + margin)
                    rect_y = seek_bar_y - 80 - bar_height
                    pygame.draw.rect(screen, (240, 240, 245), (rect_x, rect_y, bar_width, bar_height))
                    
            pygame.display.flip()
            clock.tick(FPS)
            
    else:
        # Playlist mode
        playlist = get_playlist()
        if not playlist:
            print("No audio/video files found in 'sounds' directory. Please add some!")
            app_running = False
            pygame.quit()
            if ser: ser.close()
            return
            
        playlist_index = 0
        temp_wav_path = os.path.join(tempfile.gettempdir(), "fft_temp_playback.wav")

        while app_running:
            current_file = playlist[playlist_index]
            song_name = os.path.basename(current_file)
            
            # UI: Show Loading Screen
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
                if not app_running: break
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

            local_fft_smoothed = np.zeros(N_BANDS)
            
            # State variables for UI controls
            skip_song = False
            dropdown_open = False
            target_song_index = None
            is_dragging_seek = False
            dropdown_scroll_y = 0

            while app_running and (pygame.mixer.music.get_busy() or not skip_song):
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
                        app_running = False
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
                
                if not app_running or skip_song:
                    break
                    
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
                        
                        local_fft_smoothed[i] *= 0.8
                        if local_fft_smoothed[i] < val:
                            local_fft_smoothed[i] = val

                # 5. Serial Update
                matrix = generate_spectrum_matrix(local_fft_smoothed)
                if ser and ser.is_open:
                    try:
                        ser.write(cobs.encode(matrix) + b'\x00')
                    except serial.SerialTimeoutException:
                        pass
                    except Exception as e:
                        pass

                # 6. Draw UI Elements
                available_width = cur_width * 0.9
                bar_total_area = available_width / N_BANDS
                bar_width = max(2, int(bar_total_area * 0.75))
                margin = max(1, int(bar_total_area * 0.25))
                
                max_bar_height = cur_height // 2
                graph_width = (bar_width + margin) * N_BANDS
                graph_x = (cur_width - graph_width) // 2
                
                for i in range(N_BANDS):
                    val = local_fft_smoothed[i]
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
                
                def format_time(sec):
                    m = int(sec) // 60
                    s = int(sec) % 60
                    return f"{m}:{s:02d}"
                
                time_text = hint_font.render(f"{format_time(current_time_sec)} / {format_time(total_duration_sec)}", True, (150, 150, 160))
                screen.blit(time_text, (seek_bar_x, seek_bar_y + 40))
                
                if not dropdown_open:
                    title_surf = title_font.render(song_name, True, (255, 255, 255))
                    screen.blit(title_surf, (100, 200))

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
                        display_name = os.path.splitext(name)[0]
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
                playlist_index = (playlist_index + 1) % len(playlist)

    # Cleanup
    app_running = False
    pygame.mixer.music.stop()
    pygame.quit()
    if ser:
        ser.close()
    
    try:
        if mode == 'playlist' and 'temp_wav_path' in locals() and os.path.exists(temp_wav_path):
            os.remove(temp_wav_path)
    except:
        pass

if __name__ == '__main__':
    main()
