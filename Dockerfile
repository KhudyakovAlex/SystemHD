FROM python:3.12-slim

WORKDIR /app
COPY src/emulator ./emulator

ENV BACNET_HEADLESS=1
EXPOSE 47808/udp
CMD ["python", "-m", "emulator"]
