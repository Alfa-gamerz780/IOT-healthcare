import mongoose from 'mongoose';

const assessmentSchema = new mongoose.Schema(
  {
    deviceId: {
      type: String,
      default: null,
      trim: true,
      maxlength: 64,
    },
    sourceReadingId: {
      type: mongoose.Schema.Types.Mixed,
      default: null,
    },
    inputContext: {
      type: mongoose.Schema.Types.Mixed,
      default: {},
    },
    riskLevel: {
      type: String,
      enum: ['LOW_CONCERN', 'MODERATE_CONCERN', 'HIGH_CONCERN', 'EMERGENCY', null],
      default: null,
    },
    assessmentStatus: {
      type: String,
      enum: ['completed', 'in_progress'],
      default: 'completed',
    },
    assessment: {
      type: mongoose.Schema.Types.Mixed,
      required: true,
    },
    createdAt: {
      type: Date,
      default: Date.now,
    },
  },
  {
    versionKey: false,
  }
);

assessmentSchema.index({ deviceId: 1, createdAt: -1 });
assessmentSchema.index({ createdAt: -1 });

export const Assessment = mongoose.model('Assessment', assessmentSchema);
