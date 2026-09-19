import serial
import serial.tools.list_ports
import time
from cobs import cobs

def main():
    print("--- FFT-LEDCUBE All-LED Debugger ---")
    
    # 1. Connect to Serial Port
    ports = serial.tools.list_ports.comports()
    arduino_port = None
    candidates = []
    for port in ports:
        desc = port.description.lower()
        dev = port.device.lower()
        if any(k in dev or k in desc for k in ('usb', 'stlink', 'arduino', 'ch340', 'ftdi', 'cp210', 'uart')):
            candidates.append(port.device)
    for p in candidates:
        if 'cu.' in p:
            arduino_port = p
            break
    if not arduino_port and candidates:
        arduino_port = candidates[0]

    if not arduino_port:
        print("No serial device found. Please connect the LED cube via USB.")
        return

    try:
        ser = serial.Serial(arduino_port, 115200, timeout=1)
        print(f"Connected to {arduino_port}")
    except Exception as e:
        print(f"Failed to connect: {e}")
        return

    print("Sending all-ON signal to LED cube... Press Ctrl+C to stop.")
    
    # 8x8 matrix = 64 bytes
    # 0xFF (255) means all 8 vertical LEDs in a column are ON (0b11111111)
    matrix = bytearray([0xFF] * 64)
    encoded_matrix = cobs.encode(matrix) + b'\x00'

    try:
        while True:
            # Send the frame 20 times a second to keep it alive
            ser.write(encoded_matrix)
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        # Turn off all LEDs before exiting
        off_matrix = bytearray([0x00] * 64)
        ser.write(cobs.encode(off_matrix) + b'\x00')
        ser.close()

if __name__ == '__main__':
    main()
