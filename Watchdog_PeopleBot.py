import os
import serial
import struct
import time
from collections import deque
from datetime import datetime

# Aktifkan dukungan warna & posisi kursor ANSI di terminal Windows/VS Code
os.system('')

# === KONFIGURASI PORT & TIMER WATCHDOG ===
PORT = 'COM6'
BAUDRATE = 9600

HEARTBEAT_INTERVAL = 0.40  # Kirim PULSE tiap 0.4 detik (menjaga watchdog ARCOS)
WATCHDOG_TIMEOUT   = 2.50  # Batas tunggu paket SIP masuk (deteksi putus/hang)
RECONNECT_DELAY    = 1.00  # Jeda sebelum mencoba buka ulang port COM12
UI_REFRESH_RATE    = 0.15  # Perbarui tampilan dashboard tiap 0.15 detik

# === PERINTAH PROTOKOL BINER P2OS/ARCOS (Header: FA FB) ===
CMD_SYNC0     = bytes.fromhex('FA FB 03 00 00 00')
CMD_SYNC1     = bytes.fromhex('FA FB 03 01 00 01')
CMD_SYNC2     = bytes.fromhex('FA FB 03 02 00 02')
CMD_OPEN      = bytes.fromhex('FA FB 03 01 00 01')
CMD_SONAR_ON  = bytes.fromhex('FA FB 06 1C 3B 01 00 1D 3B')
CMD_SONAR_OFF = bytes.fromhex('FA FB 06 1C 3B 00 00 1C 3B')
CMD_CLOSE     = bytes.fromhex('FA FB 03 02 00 02')
CMD_PULSE     = bytes.fromhex('FA FB 03 00 00 00')

# === KODE WARNA TERMINAL ===
RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
CYAN   = "\033[96m"


class TerminalDashboard:
    """Menampilkan data serial & status watchdog dalam format tabel tetap (tanpa scroll)."""

    def __init__(self, aktif=True):
        self.aktif = aktif
        self.status_koneksi = f"{YELLOW}MENGHUBUNGKAN KE {PORT}...{RESET}"
        self.reconnect_count = 0
        self.sonars = {}
        self.b_depan = 0
        self.b_belakang = 0
        self.voltase = 0.0
        self.odom = (0, 0, 0.0)
        self.logs = deque(maxlen=6)
        self.pertama_kali = True

    def tambah_log(self, pesan):
        waktu = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.logs.append(f"[{waktu}] {pesan}")

    def sel_sonar(self, s_id):
        if s_id == 22:
            return f"ID22: {RED}MATI {RESET}"
        if s_id not in self.sonars:
            return f"ID{s_id:02d}: {DIM}---  {RESET}"

        dist_mm = self.sonars[s_id]
        cm = dist_mm // 10
        teks = f"{cm:>3d}cm"

        if dist_mm < 500:
            warna = RED + BOLD
        elif dist_mm < 1000:
            warna = YELLOW
        elif dist_mm < 2500:
            warna = GREEN
        else:
            warna = DIM

        return f"ID{s_id:02d}: {warna}{teks}{RESET}"

    def baris_sonar(self, daftar_id):
        return "    " + "  |  ".join(self.sel_sonar(sid) for sid in daftar_id)

    def baris_bumper(self, byte_val):
        segmen = [(0x02, "02"), (0x04, "04"), (0x08, "08"), (0x10, "10"), (0x20, "20")]
        hasil = []
        for mask, lbl in segmen:
            if byte_val & mask:
                hasil.append(f"{RED}{BOLD}[{lbl}: TEKAN!]{RESET}")
            else:
                hasil.append(f"{DIM}[{lbl}: AMAN]{RESET}")
        return "  ".join(hasil)

    def render(self):
        if not self.aktif:
            return

        if self.pertama_kali:
            print("\033[2J\033[H", end="")
            self.pertama_kali = False
        else:
            print("\033[H", end="")

        ox, oy, oth = self.odom
        volt_str = f"{self.voltase:.1f} V" if self.voltase > 0 else "--.- V"
        garis_tebal = "=" * 82
        garis_tipis = "-" * 82

        lines = [
            f"{CYAN}{BOLD}{garis_tebal}{RESET}",
            f"{BOLD}  PEOPLEBOT SERIAL MONITOR & WATCHDOG  |  Port: {PORT} @ {BAUDRATE} bps (FA FB){RESET}",
            f"{CYAN}{BOLD}{garis_tebal}{RESET}",
            f"  Status Koneksi : {self.status_koneksi}    |  Reconnect: {BOLD}{self.reconnect_count}x{RESET}",
            f"  Baterai Robot  : {CYAN}{volt_str:<8}{RESET}                   |  Odometri : X:{ox:+d}  Y:{oy:+d}  ({oth:5.1f}°)",
            f"{DIM}{garis_tipis}{RESET}",
            f"{BOLD}  [1] SONAR BODI BAWAH - DEPAN (ID 00 - 07){RESET}",
            self.baris_sonar([0, 1, 2, 3]),
            self.baris_sonar([4, 5, 6, 7]),
            "",
            f"{BOLD}  [2] SONAR BODI BAWAH - BELAKANG (ID 08 - 15){RESET}",
            self.baris_sonar([8, 9, 10, 11]),
            self.baris_sonar([12, 13, 14, 15]),
            "",
            f"{BOLD}  [3] SONAR MENARA ATAS - DEPAN (ID 16 - 23){RESET}",
            self.baris_sonar([16, 17, 18, 19]),
            self.baris_sonar([20, 21, 22, 23]),
            f"{DIM}{garis_tipis}{RESET}",
            f"{BOLD}  [4] SENSOR BUMPER (Bitmask Real-Time){RESET}",
            f"    Depan    [0x{self.b_depan:02X}] :  {self.baris_bumper(self.b_depan)}",
            f"    Belakang [0x{self.b_belakang:02X}] :  {self.baris_bumper(self.b_belakang)}",
            f"{DIM}{garis_tipis}{RESET}",
            f"{BOLD}  [5] LOG WATCHDOG & TRIGGER BUMPER (6 Kejadian Terakhir){RESET}",
        ]

        for i in range(6):
            if i < len(self.logs):
                lines.append(f"    {self.logs[i]}")
            else:
                lines.append(f"    {DIM}-{RESET}")

        lines.append(f"{CYAN}{BOLD}{garis_tebal}{RESET}")
        lines.append(f"  {DIM}Tekan Ctrl+C untuk menutup sesi & keluar dengan aman.{RESET}")

        output = "\n".join(line + "\033[K" for line in lines) + "\n\033[J"
        print(output, end="", flush=True)


def tunggu_balasan_sync(ser, kode_sync, batas_waktu=0.75):
    """Memastikan robot benar-benar membalas paket SYNC0 / SYNC1 / SYNC2."""
    tenggat = time.time() + batas_waktu
    buf = bytearray()

    while time.time() < tenggat:
        if ser.in_waiting > 0:
            buf.extend(ser.read(ser.in_waiting))
        else:
            b = ser.read(1)
            if b:
                buf.extend(b)

        while len(buf) >= 3:
            if buf[0] != 0xFA or buf[1] != 0xFB:
                del buf[0]
                continue
            pkt_len = buf[2]
            if len(buf) < 3 + pkt_len:
                break
            payload = bytes(buf[3:3 + pkt_len])
            del buf[:3 + pkt_len]

            if len(payload) >= 1 and payload[0] == kode_sync:
                return True
    return False


def lakukan_handshake(ser):
    """Urutan inisialisasi sesi komunikasi: CLOSE -> SYNC0-2 -> OPEN -> SONAR_ON."""
    ser.reset_input_buffer()
    ser.reset_output_buffer()

    ser.write(CMD_CLOSE)
    time.sleep(0.15)
    ser.reset_input_buffer()

    for kode, cmd in [(0x00, CMD_SYNC0), (0x01, CMD_SYNC1), (0x02, CMD_SYNC2)]:
        ser.write(cmd)
        if not tunggu_balasan_sync(ser, kode):
            raise ConnectionError(f"Tidak ada balasan SYNC{kode} dari controller robot")

    ser.write(CMD_OPEN)
    time.sleep(0.15)
    ser.write(CMD_SONAR_ON)
    time.sleep(0.15)
    ser.write(CMD_PULSE)


def jalankan_watchdog(on_sip_data=None, tampilkan_ui=True):
    """
    Loop utama komunikasi serial dengan TX/RX Watchdog & Dashboard Terminal.
    Parameter:
    - on_sip_data : fungsi callback opsional on_sip_data(data: dict) tiap paket SIP masuk
    - tampilkan_ui: True untuk menampilkan tabel dashboard terminal, False jika modul luar cetak log sendiri
    """
    ui = TerminalDashboard(aktif=tampilkan_ui)
    pernah_terhubung = False
    prev_bumper = (0, 0)

    ui.tambah_log("Memulai Serial Watchdog PeopleBot...")
    ui.render()

    try:
        while True:
            ser = None
            try:
                ser = serial.Serial(PORT, BAUDRATE, timeout=0.05, write_timeout=0.50)
                time.sleep(0.25)

                lakukan_handshake(ser)

                sekarang = time.time()
                last_pulse = sekarang
                last_rx = sekarang + 1.0
                last_ui = 0.0
                rx_buffer = bytearray()

                pernah_terhubung = True
                ui.status_koneksi = f"{GREEN}{BOLD}ONLINE (Watchdog TX/RX Aktif){RESET}"
                ui.tambah_log(f"{GREEN}[ONLINE]{RESET} Terhubung ke {PORT} (Total reconnect: {ui.reconnect_count}x)")
                ui.render()

                # === LOOP PENGAWASAN KONEKSI AKTIF ===
                while True:
                    now = time.time()

                    # 1. TX WATCHDOG: Kirim detak jantung PULSE rutin tiap 0.4 detik
                    if now - last_pulse >= HEARTBEAT_INTERVAL:
                        ser.write(CMD_PULSE)
                        last_pulse = now

                    # 2. RX WATCHDOG: Cek jika paket telemetri SIP berhenti > 2.5 detik
                    if now - last_rx > WATCHDOG_TIMEOUT:
                        raise serial.SerialException(
                            f"RX Watchdog Timeout ({now - last_rx:.1f}s tanpa data)"
                        )

                    # 3. Kuras buffer serial sekaligus
                    if ser.in_waiting > 0:
                        rx_buffer.extend(ser.read(ser.in_waiting))
                    else:
                        chunk = ser.read(1)
                        if chunk:
                            rx_buffer.extend(chunk)

                    # 4. Ekstrak paket lengkap (FA FB <len> <payload>)
                    while len(rx_buffer) >= 3:
                        if rx_buffer[0] != 0xFA or rx_buffer[1] != 0xFB:
                            del rx_buffer[0]
                            continue

                        pkt_len = rx_buffer[2]
                        total_frame = 3 + pkt_len
                        if len(rx_buffer) < total_frame:
                            break

                        payload = bytes(rx_buffer[3:total_frame])
                        del rx_buffer[:total_frame]

                        # Parsing paket SIP (0x32 / 0x33)
                        if len(payload) > 20 and payload[0] in (0x32, 0x33):
                            last_rx = time.time()

                            raw_x, raw_y, raw_th = struct.unpack('<hhh', payload[1:7])
                            theta_deg = (raw_th * 360.0) / 4096.0
                            ui.odom = (raw_x, raw_y, theta_deg)
                            ui.voltase = payload[11] / 10.0

                            ui.b_belakang = payload[12]
                            ui.b_depan = payload[13]

                            sonar_count = payload[19]
                            for i in range(sonar_count):
                                idx = 20 + (i * 3)
                                if idx + 2 < len(payload) - 2:
                                    s_id = payload[idx]
                                    dist = payload[idx + 1] | (payload[idx + 2] << 8)
                                    ui.sonars[s_id] = dist

                            # Catat trigger bumper saat ditekan
                            if (ui.b_depan, ui.b_belakang) != prev_bumper:
                                if ui.b_depan != 0 or ui.b_belakang != 0:
                                    ui.tambah_log(
                                        f"{YELLOW}[BUMPER]{RESET} Depan: 0x{ui.b_depan:02X} | "
                                        f"Belakang: 0x{ui.b_belakang:02X} -> Koneksi tetap ONLINE"
                                    )
                                prev_bumper = (ui.b_depan, ui.b_belakang)

                            # Kirim snapshot data terbaru ke modul eksternal (jika terdaftar)
                            if on_sip_data is not None:
                                paket_sip = {
                                    "timestamp": last_rx,
                                    "sonars": ui.sonars.copy(),
                                    "bumper_depan": ui.b_depan,
                                    "bumper_belakang": ui.b_belakang,
                                    "voltase": ui.voltase,
                                    "odom": ui.odom,
                                }
                                try:
                                    on_sip_data(paket_sip)
                                except Exception as cb_err:
                                    ui.tambah_log(f"{RED}[CALLBACK ERR]{RESET} {cb_err}")

                    # 5. Perbarui tampilan dashboard terminal secara halus
                    if now - last_ui >= UI_REFRESH_RATE:
                        ui.render()
                        last_ui = now

            except FileNotFoundError:
                ui.status_koneksi = f"{YELLOW}MENUNGGU PORT {PORT}...{RESET}"
                ui.sonars.clear()
                ui.tambah_log(f"{YELLOW}[MENUNGGU]{RESET} Port {PORT} belum terdeteksi...")
                ui.render()

            except (ConnectionError, serial.SerialException, PermissionError, OSError) as e:
                if pernah_terhubung:
                    ui.reconnect_count += 1
                    pernah_terhubung = False
                ui.status_koneksi = f"{RED}{BOLD}TERPUTUS! Reconnect #{ui.reconnect_count}...{RESET}"
                ui.sonars.clear()
                ui.tambah_log(f"{RED}[TERPUTUS]{RESET} {e} -> Auto-reconnect #{ui.reconnect_count}...")
                ui.render()

            finally:
                if ser is not None and ser.is_open:
                    try:
                        ser.close()
                    except Exception:
                        pass

            time.sleep(RECONNECT_DELAY)

    except KeyboardInterrupt:
        print(f"\n{YELLOW}[STOP] Menutup sesi komunikasi dengan aman...{RESET}")
        try:
            with serial.Serial(PORT, BAUDRATE, timeout=0.2) as ser_close:
                ser_close.write(CMD_SONAR_OFF)
                time.sleep(0.08)
                ser_close.write(CMD_CLOSE)
                ser_close.flush()
        except Exception:
            pass
        print(f"{GREEN}[SELESAI] Port serial ditutup bersih.{RESET}")


if __name__ == "__main__":
    jalankan_watchdog()
