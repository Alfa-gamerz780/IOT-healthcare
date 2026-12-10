import 'dotenv/config';
import mongoose from 'mongoose';
import { createApp } from './app.js';
import { createMLBridge } from './utils/mlBridge.js';

const PORT = Number.parseInt(process.env.PORT ?? '5000', 10);
const MONGODB_URI = process.env.MONGODB_URI ?? 'mongodb://127.0.0.1:27017/iot_healthcare';

async function start() {
  const mlBridge = createMLBridge();
  try {
    await mongoose.connect(MONGODB_URI);
    console.log('[db] Connected to MongoDB');

    const app = createApp({
      apiKey: process.env.DEVICE_API_KEY,
      mlBridge,
    });
    // Listen on 0.0.0.0 so the ESP32-C3 on the same Wi-Fi LAN can reach this server
    const server = app.listen(PORT, '0.0.0.0', () => {
      console.log(`[server] Listening on http://0.0.0.0:${PORT}`);
      mlBridge
        .health()
        .then((info) => console.log(`[ml] Model ready: ${info.model}`))
        .catch((mlErr) => console.warn(`[ml warn] Warmup failed: ${mlErr.message}`));
    });

    const shutdown = async () => {
      await mlBridge.close();
      server.close(() => process.exit(0));
    };
    process.once('SIGINT', shutdown);
    process.once('SIGTERM', shutdown);
  } catch (err) {
    await mlBridge.close();
    console.error('[startup error] Failed to connect to MongoDB:', err.message);
    process.exit(1);
  }
}

start();
