import os
import time
import pika
from dotenv import load_dotenv

load_dotenv()

user = os.getenv('RABBITMQ_USER', 'guest')
password = os.getenv('RABBITMQ_PASSWORD', 'guest')
host = os.getenv('RABBITMQ_HOST', 'localhost')
queue_name = os.getenv('RABBITMQ_QUEUE', 'control')

# Koneksi ke RabbitMQ lokal (AMQP standar di port 5672)
credentials = pika.PlainCredentials(user, password)
parameters = pika.ConnectionParameters(host, 5672, '/', credentials)
connection = pika.BlockingConnection(parameters)
channel = connection.channel()

print("=== REMOTE CONTROL P3-DX ===")
print("Ketik perintah dalam format: left,right")
print("Contoh: 20,20 atau -20,-20")
print("Ketik 'q' untuk keluar.\n")

try:
    while True:
        cmd = input("Masukkan perintah > ")
        if cmd.lower() == 'q':
            break
        try:
            # Validasi format
            l, r = cmd.split(',')
            int(l); int(r)
            
            # Kirim ke RabbitMQ
            channel.basic_publish(exchange='', routing_key=queue_name, body=cmd)
            print(f"[*] Terkirim: {cmd}")
        except ValueError:
            print("[!] Format salah! Gunakan format left,right (contoh: 20,20)")
except KeyboardInterrupt:
    print("\nKeluar...")
finally:
    connection.close()