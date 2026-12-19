from django.test import TestCase

# Create your tests here.
import socket

ip = "192.168.100.146"
ports = [80, 443, 554, 8000, 8080, 8443, 8888, 37777]

for p in ports:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    ok = s.connect_ex((ip, p)) == 0
    print(f"{p}: {'OPEN' if ok else 'closed'}")
    s.close()
