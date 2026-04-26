import { IsOptional, IsString } from 'class-validator';

export class GithubOAuthStartDto {
    @IsOptional()
    @IsString()
    returnTo?: string;
}
