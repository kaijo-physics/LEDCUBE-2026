import serial
import serial.tools.list_ports
import time
import threading
from cobs import cobs

def get_serial_port():
    ports = serial.tools.list_ports.comports()
    candidates = []
    for port in ports:
        desc = port.description.lower()
        dev = port.device.lower()
        if any(k in dev or k in desc for k in ('usb', 'stlink', 'arduino', 'ch340', 'ftdi', 'cp210', 'uart')):
            candidates.append(port.device)
    for p in candidates:
        if 'cu.' in p:
            return p
    if candidates:
        return candidates[0]
    return None

def main():
    print("--- FFT-LEDCUBE Coordinate Debugger ---")
    port = get_serial_port()
    if not port:
        print("No serial device found.")
        return
    
    try:
        ser = serial.Serial(port, 115200, timeout=1)
        print(f"Connected to {port}")
    except Exception as e:
        print(f"Failed to connect: {e}")
        return

    current_matrix = bytearray([0x00] * 64)
    running = True

    # バックグラウンドでの連続送信を廃止（通信の衝突によるチカチカを防ぐため）
    # 代わりに、コマンド入力時に確実に行き渡るよう数回だけ送信します。

    print("\n==================================================")
    print("使い方: X Y Z の座標を入力してください (0〜7)")
    print("例: 0 0 0 (特定の1つのLEDを光らせる)")
    print("例: 0 0 * (Z軸方向の1列をすべて光らせる)")
    print("例: * 3 3 (X軸方向の1列をすべて光らせる)")
    print("終了するには 'q' または 'exit' を入力")
    print("==================================================")

    try:
        while True:
            cmd = input("\nX Y Z > ").strip().lower()
            if cmd in ('q', 'exit', 'quit'):
                break
            
            parts = cmd.split()
            if len(parts) != 3:
                print("エラー: スペース区切りで X Y Z を入力してください。")
                continue
            
            x_str, y_str, z_str = parts
            
            # Reset matrix
            for i in range(64):
                current_matrix[i] = 0x00
                
            try:
                x_vals = range(8) if x_str == '*' else [int(x_str)]
                y_vals = range(8) if y_str == '*' else [int(y_str)]
                z_vals = range(8) if z_str == '*' else [int(z_str)]
                
                count = 0
                for x in x_vals:
                    for y in y_vals:
                        for z in z_vals:
                            if 0 <= x <= 7 and 0 <= y <= 7 and 0 <= z <= 7:
                                # main.py と同じ計算式でビットを立てる
                                current_matrix[8 * (7 - z) + x] |= (0b10000000 >> y)
                                count += 1
                
                if count > 0:
                    print(f"[{cmd}] の条件で {count} 個のLEDを点灯させました。")
                    # シリアル通信の競合を防ぐため、コマンド入力時に数回だけ送信する
                    if ser and ser.is_open:
                        for _ in range(5):
                            try:
                                ser.write(cobs.encode(current_matrix) + b'\x00')
                            except:
                                pass
                            time.sleep(0.05)
                else:
                    print("指定された座標が範囲外(0〜7)です。")
            except ValueError:
                print("エラー: 0〜7の数字、または '*' (すべて) を入力してください。")
    
    except KeyboardInterrupt:
        pass
    finally:
        running = False
        time.sleep(0.1)
        # Turn off
        off_matrix = bytearray([0x00] * 64)
        if ser and ser.is_open:
            try:
                ser.write(cobs.encode(off_matrix) + b'\x00')
                ser.close()
            except:
                pass
        print("\n終了しました。")

if __name__ == '__main__':
    main()