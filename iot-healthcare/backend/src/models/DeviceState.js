import mongoose from 'mongoose';

const deviceStateSchema = new mongoose.Schema(
  {
    deviceId: {
      type: String,
      required: true,
      unique: true,
      trim: true,
      maxlength: 64,
    },
    status: {
      type: String,
      enum: ['idle', 'requested', 'measuring', 'completed', 'failed'],
      default: 'idle',
    },
    activeTestId: {
      type: String,
      default: null,
    },
    lastCompletedTestId: {
      type: String,
      default: null,
    },
    lastReadingId: {
      type: mongoose.Schema.Types.Mixed,
      default: null,
    },
    lastError: {
      type: String,
      default: null,
    },
    max30100Connected: {
      type: Boolean,
      default: null,
    },
    ds18b20Connected: {
      type: Boolean,
      default: null,
    },
    measurementDurationSec: {
      type: Number,
      default: 30,
      min: 10,
      max: 120,
    },
    lastSeenAt: {
      type: Date,
      default: Date.now,
    },
    requestedAt: {
      type: Date,
      default: null,
    },
    startedAt: {
      type: Date,
      default: null,
    },
    completedAt: {
      type: Date,
      default: null,
    },
  },
  {
    versionKey: false,
  }
);

deviceStateSchema.index({ lastSeenAt: -1 });

export const DeviceState = mongoose.model('DeviceState', deviceStateSchema);
