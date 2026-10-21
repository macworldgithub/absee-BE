import {
  Injectable,
  UnauthorizedException,
  ConflictException,
  BadRequestException,
  OnModuleInit,
  Logger,
} from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { JwtService } from '@nestjs/jwt';
import * as bcrypt from 'bcryptjs';
import { User, UserDocument } from './schemas/user.schema';
import { RegisterDto } from './dto/register.dto';
import { LoginDto } from './dto/login.dto';

export interface UserSession {
  id: string;
  name: string;
  email: string;
  role: string;
  dealership: string;
  dealerId: number;
  token: string;
}

@Injectable()
export class AuthService implements OnModuleInit {
  private readonly logger = new Logger(AuthService.name);

  constructor(
    @InjectModel(User.name) private readonly userModel: Model<UserDocument>,
    private readonly jwtService: JwtService,
  ) {}

  /**
   * Ensure Neil's production credentials exist in the MongoDB database on startup
   */
  async onModuleInit() {
    try {
      const email = 'neil@booranmotors.com.au';
      const existingUser = await this.userModel.findOne({ email });

      if (!existingUser) {
        const hashedPassword = await bcrypt.hash('Devs123!!', 10);
        await this.userModel.create({
          name: 'Neil Heveren',
          email,
          password: hashedPassword,
          role: 'ADMIN',
          dealership: 'Booran Cheltenham Group',
          dealerId: 783,
          isActive: true,
          lastLogin: new Date(),
        });
        this.logger.log(`✓ Seeded production admin user into MongoDB: ${email}`);
      } else {
        // Ensure password is up to date with Devs123!!
        const isMatch = await bcrypt.compare('Devs123!!', existingUser.password);
        if (!isMatch) {
          existingUser.password = await bcrypt.hash('Devs123!!', 10);
          await existingUser.save();
          this.logger.log(`✓ Updated password for production user in MongoDB: ${email}`);
        } else {
          this.logger.log(`✓ Production user verified in MongoDB: ${email}`);
        }
      }
    } catch (err: any) {
      this.logger.error(`Error during user DB initialization: ${err.message}`);
    }
  }

  /**
   * Register a new user and return JWT session
   */
  async register(registerDto: RegisterDto) {
    const { name, email, password, dealership, dealerId, role } = registerDto;

    if (!name || !email || !password) {
      throw new BadRequestException('Name, email, and password are required');
    }

    if (password.length < 6) {
      throw new BadRequestException('Password must be at least 6 characters');
    }

    const normalizedEmail = email.toLowerCase().trim();
    const existing = await this.userModel.findOne({ email: normalizedEmail });
    if (existing) {
      throw new ConflictException('An account with this email address already exists');
    }

    const hashedPassword = await bcrypt.hash(password, 10);
    const newUser = await this.userModel.create({
      name: name.trim(),
      email: normalizedEmail,
      password: hashedPassword,
      dealership: dealership || 'Booran Cheltenham Group',
      dealerId: dealerId || 783,
      role: role || 'ADMIN',
      isActive: true,
      lastLogin: new Date(),
    });

    const payload = { sub: newUser._id.toString(), email: newUser.email, role: newUser.role };
    const token = this.jwtService.sign(payload);

    return {
      success: true,
      message: 'Registration successful',
      token,
      user: {
        id: newUser._id.toString(),
        name: newUser.name,
        email: newUser.email,
        role: newUser.role,
        dealership: newUser.dealership,
        dealerId: newUser.dealerId,
      },
    };
  }

  /**
   * Authenticate an existing user and return JWT session
   */
  async login(loginDto: LoginDto) {
    const email = (loginDto.email || loginDto.username || '').toLowerCase().trim();
    const password = loginDto.password;

    if (!email || !password) {
      throw new BadRequestException('Email and password are required');
    }

    const user = await this.userModel.findOne({ email });
    if (!user) {
      throw new UnauthorizedException('Invalid email or password');
    }

    if (!user.isActive) {
      throw new UnauthorizedException('Account is deactivated. Please contact your administrator.');
    }

    const isMatch = await bcrypt.compare(password, user.password);
    if (!isMatch) {
      throw new UnauthorizedException('Invalid email or password');
    }

    user.lastLogin = new Date();
    await user.save();

    const payload = { sub: user._id.toString(), email: user.email, role: user.role };
    const token = this.jwtService.sign(payload);

    return {
      success: true,
      message: 'Login successful',
      token,
      user: {
        id: user._id.toString(),
        name: user.name,
        email: user.email,
        role: user.role,
        dealership: user.dealership,
        dealerId: user.dealerId,
      },
    };
  }

  /**
   * Retrieve current user profile by MongoDB ID
   */
  async getProfile(userId: string) {
    const user = await this.userModel.findById(userId).select('-password');
    if (!user) {
      throw new UnauthorizedException('User not found');
    }
    return {
      id: user._id.toString(),
      name: user.name,
      email: user.email,
      role: user.role,
      dealership: user.dealership,
      dealerId: user.dealerId,
      createdAt: (user as any).createdAt,
      lastLogin: user.lastLogin,
    };
  }

  /**
   * Fallback session for legacy requests
   */
  async getSession(): Promise<UserSession> {
    const user = await this.userModel.findOne({ email: 'neil@booranmotors.com.au' }).select('-password');
    if (user) {
      const payload = { sub: user._id.toString(), email: user.email, role: user.role };
      const token = this.jwtService.sign(payload);
      return {
        id: user._id.toString(),
        name: user.name,
        email: user.email,
        role: user.role,
        dealership: user.dealership,
        dealerId: user.dealerId,
        token,
      };
    }
    return {
      id: 'default',
      name: 'Neil Heveren',
      email: 'neil@booranmotors.com.au',
      role: 'ADMIN',
      dealership: 'Booran Cheltenham Group',
      dealerId: 783,
      token: '',
    };
  }
}
