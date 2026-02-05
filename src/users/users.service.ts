import { Injectable } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as bcrypt from 'bcrypt';
import { User, UserDocument } from './schemas/user.schema';
import { CreateUserDto, UpdateUserDto } from './dto/user.dto';

/**
 * Service utilisateur
 * Gère les opérations CRUD et les interactions avec la base de données
 */
@Injectable()
export class UsersService {
  constructor(@InjectModel(User.name) private userModel: Model<UserDocument>) {}

  /**
   * Créer un nouvel utilisateur
   */
  async create(createUserDto: CreateUserDto): Promise<UserDocument> {
    // Hasher le mot de passe avant de le stocker (si fourni)
    const userWithHashedPassword = createUserDto.password
      ? {
          ...createUserDto,
          password: await bcrypt.hash(createUserDto.password, 10),
        }
      : createUserDto;
    
    const newUser = new this.userModel(userWithHashedPassword);
    return newUser.save();
  }

  /**
   * Trouver un utilisateur par email
   */
  async findByEmail(email: string): Promise<UserDocument | null> {
    return this.userModel.findOne({ email: email.toLowerCase() });
  }

  /**
   * Trouver un utilisateur par ID
   */
  async findById(id: string): Promise<UserDocument | null> {
    return this.userModel.findById(id);
  }

  /**
   * Trouver tous les utilisateurs
   */
  async findAll(): Promise<UserDocument[]> {
    return this.userModel.find({ isActive: true });
  }

  /**
   * Mettre à jour le profil utilisateur
   */
  async updateProfile(
    id: string,
    updateUserDto: UpdateUserDto,
  ): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(id, updateUserDto, {
      new: true,
    });
  }

  /**
   * Mettre à jour le refresh token
   */
  async updateRefreshToken(
    id: string,
    refreshToken: string,
  ): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { refreshToken },
      { new: true },
    );
  }

  /**
   * Mettre à jour la date du dernier login
   */
  async updateLastLogin(id: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { lastLogin: new Date() },
      { new: true },
    );
  }

  /**
   * Supprimer un utilisateur (soft delete)
   */
  async softDelete(id: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { isActive: false },
      { new: true },
    );
  }

  /**
   * Vérifier si un utilisateur existe
   */
  async userExists(email: string): Promise<boolean> {
    const user = await this.findByEmail(email);
    return !!user;
  }

  /**
   * Trouver un utilisateur par adresse wallet
   */
  async findByWalletAddress(walletAddress: string): Promise<UserDocument | null> {
    return this.userModel.findOne({ 
      walletAddress: walletAddress.toLowerCase() 
    });
  }

  /**
   * Mettre à jour le nonce pour un utilisateur
   */
  async updateNonce(
    walletAddress: string,
    nonce: string,
    expiresAt: Date,
  ): Promise<UserDocument> {
    return this.userModel.findOneAndUpdate(
      { walletAddress: walletAddress.toLowerCase() },
      { nonce, nonceExpiresAt: expiresAt },
      { new: true, upsert: true, setDefaultsOnInsert: true },
    );
  }

  /**
   * Créer un utilisateur Web3 (sans email/password)
   */
  async createWeb3User(walletAddress: string): Promise<UserDocument> {
    const newUser = new this.userModel({
      walletAddress: walletAddress.toLowerCase(),
      firstName: 'Web3',
      lastName: 'User',
      isVerified: true, // Les utilisateurs Web3 sont vérifiés par défaut (signature)
    });
    return newUser.save();
  }
}
