FROM python:3.12-slim

WORKDIR /app

# libpcap enables Scapy Layer-2 sniffing/ARP without fallback warnings
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpcap0.8 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["pytest"]
