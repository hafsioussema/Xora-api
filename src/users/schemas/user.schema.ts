import mongoose, { Schema, Prop, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';
import * as bcrypt from 'bcrypt';

/**
 * Énumération des rôles utilisateur
 */
export enum UserRole {
  USER = 'user',
  ADMIN = 'admin',
  DEVELOPER = 'developer',
}

/**
 * Schéma User MongoDB
 * Gère les informations de base, l'authentification et les métadonnées utilisateur
 */
@Schema({ timestamps: true })
export class User extends Document {
  @Prop({ required: true, unique: true, lowercase: true, trim: true })
  email: string;

  @Prop({ required: true })
  password: string;

  @Prop({ required: true })
  firstName: string;

  @Prop({ required: true })
  lastName: string;

  @Prop({ default: '' })
  bio: string;

  @Prop({ default: null })
  walletAddress: string | null;

  @Prop({ default: null })
  profilePicture: string | null;

  @Prop({ type: String, enum: UserRole, default: UserRole.USER })
  role: UserRole;

  @Prop({ default: false })
  isVerified: boolean;

  @Prop({ default: true })
  isActive: boolean;

  @Prop({ default: null })
  lastLogin: Date | null;

  @Prop({ default: null })
  refreshToken: string | null;

  // Timestamps automatiques (createdAt, updatedAt)
}

/**
 * Instance du schéma User
 */
export const UserSchema = SchemaFactory.createForClass(User);

/**
 * Middleware Mongoose pour hasher le mot de passe avant sauvegarde
 */
UserSchema.pre('save', async function (next: any) {
  if (!this.isModified('password')) {
    return next();
  }

  try {
    const salt = await bcrypt.genSalt(10);
    this.password = await bcrypt.hash(this.password, salt);
    return next();
  } catch (error) {
    return next(error as Error);
  }
});

/**
 * Méthode pour comparer les mots de passe
 */
UserSchema.methods.comparePassword = async function (
  candidatePassword: string,
): Promise<boolean> {
  return bcrypt.compare(candidatePassword, this.password);
};

/**
 * Méthode pour masquer les données sensibles lors de la sérialisation
 */
UserSchema.methods.toJSON = function () {
  const userObj = this.toObject();
  delete userObj.password;
  delete userObj.refreshToken;
  return userObj;
};

export type UserDocument = User & Document;
