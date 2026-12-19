import mongoose from 'mongoose';

const readingSchema = new mongoose.Schema(
  {
    deviceId: {
      type: String,
      required: true,
      trim: true,
      maxlength: 64,
    },
    testId: {
      type: String,
      default: null,
      trim: true,
      maxlength: 80,
      index: true,
    },
    bpm: {
      type: Number,
      default: null,
      min: 0,
      max: 250,
    },
    spo2: {
      type: Number,
      default: null,
      min: 0,
      max: 100,
    },
    tempC: {
      type: Number,
      default: null,
      min: 15,
      max: 45,
    },
    fingerDetected: {
      type: Boolean,
      default: true,
    },
    alerts: {
      type: [String],
      default: [],
    },
    mlRiskLevel: {
      type: String,
      enum: ['LOW_CONCERN', 'MODERATE_CONCERN', 'HIGH_CONCERN', 'EMERGENCY', null],
      default: null,
    },
    mlAssessment: {
      type: mongoose.Schema.Types.Mixed,
      default: null,
    },
    mlAssessedAt: {
      type: Date,
      default: null,
    },
    recordedAt: {
      type: Date,
      default: Date.now,
    },
  },
  {
    versionKey: false,
  }
);

readingSchema.index({ deviceId: 1, recordedAt: -1 });
readingSchema.index({ recordedAt: -1 });

export const Reading = mongoose.model('Reading', readingSchema);
