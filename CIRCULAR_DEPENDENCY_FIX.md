# Circular Dependency Fix - Backend Module Resolution

## Issue
The NestJS backend was throwing an error on startup:

```
UndefinedModuleException: Nest cannot create the AIModule instance.
The module at index [2] of the AIModule "imports" array is undefined.
```

## Root Cause
There was a **circular dependency** between modules:
- `AIModule` imports `WorkflowsModule`
- `WorkflowsModule` imports `AIModule`

This created a module resolution loop that NestJS couldn't resolve.

## Solution
Used NestJS's `forwardRef()` pattern to break the circular dependency:

### Files Modified

**1. `src/ai/ai.module.ts`**
```typescript
import { Module, forwardRef } from '@nestjs/common';
// ...

@Module({
    imports: [
        ConfigModule,
        ScrapingModule,
        forwardRef(() => WorkflowsModule),  // ← Fixed: wrapped in forwardRef
        MongooseModule.forFeature([...]),
    ],
    // ...
})
export class AIModule { }
```

**2. `src/workflows/workflows.module.ts`**
```typescript
import { Module, forwardRef } from '@nestjs/common';
// ...

@Module({
    imports: [
        MongooseModule.forFeature([...]),
        ConfigModule,
        forwardRef(() => AIModule),  // ← Fixed: wrapped in forwardRef
    ],
    // ...
})
export class WorkflowsModule { }
```

## How forwardRef() Works

`forwardRef()` tells NestJS to defer module resolution until they're both fully initialized. This breaks the circular dependency while maintaining the module relationships needed at runtime.

## Verification

✅ Backend compiles successfully
✅ NestJS initializes without errors
✅ Circular dependency resolved

## Impact

- No changes to functionality
- No API changes
- No breaking changes
- All services and controllers work as before
