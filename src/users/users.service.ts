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
  constructor(@InjectModel(User.name) private userModel: Model<UserDocument>) { }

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
    const user = await this.userModel.findById(id);
    if (user) {
    }
    return user;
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
   * Mettre à jour le nonce pour un utilisateur existant (ne crée PAS de nouveau user)
   */
  async updateNonce(
    walletAddress: string,
    nonce: string,
    expiresAt: Date,
  ): Promise<UserDocument | null> {
    return this.userModel.findOneAndUpdate(
      { walletAddress: walletAddress.toLowerCase() },
      { nonce, nonceExpiresAt: expiresAt },
      { new: true },
    );
  }

  /**
   * Valider et invalider le nonce de manière atomique
   * ✅ ATOMIC OPERATION: Verifies nonce validity and clears it in one DB operation
   * ✅ Prevents replay attacks from race conditions
   * 
   * Returns the user if nonce is valid, throws error if invalid/expired
   */
  async validateAndInvalidateNonce(
    walletAddress: string,
    expectedNonce: string,
  ): Promise<UserDocument> {
    const normalizedWallet = walletAddress.toLowerCase();

    // Atomic operation: verify nonce is correct AND not expired AND invalidate in single DB call
    const updatedUser = await this.userModel.findOneAndUpdate(
      {
        walletAddress: normalizedWallet,
        nonce: expectedNonce,
        nonceExpiresAt: { $gt: new Date() }, // Only match if nonce is NOT expired
      },
      {
        $set: { nonce: null, nonceExpiresAt: null },
      },
      { new: true }
    );

    if (!updatedUser) {
      throw new Error('Invalid nonce or nonce expired');
    }

    return updatedUser;
  }

  /**
   * Valider et invalider le nonce pour un utilisateur (par userId, pas par wallet)
   * ✅ ATOMIC OPERATION: Used for wallet linking where user is already authenticated
   * ✅ Prevents replay attacks and ensures nonce is cleared atomically
   */
  async validateAndInvalidateNonceByUserId(
    userId: string,
    expectedNonce: string,
  ): Promise<UserDocument> {
    // Atomic operation: verify nonce matches AND is not expired AND invalidate in single DB call
    const updatedUser = await this.userModel.findOneAndUpdate(
      {
        _id: userId,
        nonce: expectedNonce,
        nonceExpiresAt: { $gt: new Date() }, // Only match if nonce is NOT expired
      },
      {
        $set: { nonce: null, nonceExpiresAt: null },
      },
      { new: true }
    );

    if (!updatedUser) {
      throw new Error('Invalid nonce or nonce expired');
    }

    return updatedUser;
  }

  /**
   * Lier un wallet à un utilisateur existant (pour la conversion Web2 -> Web2+Web3)
   * ✅ ATOMIC OPERATION: Uses MongoDB transaction to prevent race conditions
   * ✅ Ensures wallet uniqueness even under concurrent requests
   */
  async linkWalletToUser(
    userId: string,
    walletAddress: string,
  ): Promise<UserDocument> {
    const normalizedWallet = walletAddress.toLowerCase();

    // Start atomic transaction to prevent race condition
    const session = await this.userModel.startSession();
    session.startTransaction();

    try {
      // Step 1: Atomic check - verify wallet is not linked to another user
      const conflictingUser = await this.userModel.findOne(
        {
          walletAddress: normalizedWallet,
          _id: { $ne: userId } // Exclude current user
        },
        {},
        { session }
      );

      if (conflictingUser) {
        throw new Error('Wallet already linked to another account');
      }

      // Step 2: Atomic update - link wallet to this user
      // Use findOneAndUpdate with _id filter to ensure we're updating the right user
      const updatedUser = await this.userModel.findOneAndUpdate(
        { _id: userId },
        {
          walletAddress: normalizedWallet,
          walletLinkVerifiedAt: new Date(),
          isVerified: true,
        },
        { new: true, session }
      );

      if (!updatedUser) {
        throw new Error('User not found');
      }

      // Step 3: Commit transaction (all or nothing)
      await session.commitTransaction();
      return updatedUser;
    } catch (error) {
      // Rollback transaction on error
      await session.abortTransaction();
      throw error;
    } finally {
      await session.endSession();
    }
  }

  /**
   * Délier un wallet d'un utilisateur
   */
  async unlinkWallet(userId: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      userId,
      {
        walletAddress: null,
        walletLinkVerifiedAt: null,
        nonce: null,
        nonceExpiresAt: null,
      },
      { new: true },
    );
  }
}
