// first-divergence: LLVM pass that records volatile accesses.
// SPDX-License-Identifier: MIT
//
//   clang -fpass-plugin=FdivPass.so ...
//
// Reads are recorded AFTER they happen, using the value the program already
// loaded: reading a peripheral register twice can change its state.
// Writes are recorded BEFORE they happen: a write can raise an interrupt, and
// the interrupt's own accesses must come later in the log.
#include "llvm/ADT/SmallVector.h"
#include "llvm/Analysis/ValueTracking.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Module.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Passes/PassPlugin.h"
#include "llvm/Support/raw_ostream.h"

using namespace llvm;

namespace {

void warn(const Instruction &I, const Twine &Msg) {
  errs() << "fdiv: warning: ";
  if (const DebugLoc &DL = I.getDebugLoc())
    errs() << DL->getFilename() << ":" << DL.getLine() << ": ";
  errs() << Msg << " in " << I.getFunction()->getName() << "\n";
}

struct FdivPass : PassInfoMixin<FdivPass> {
  // Run on optnone (-O0) functions too.
  static bool isRequired() { return true; }

  PreservedAnalyses run(Module &M, ModuleAnalysisManager &) {
    LLVMContext &C = M.getContext();
    Type *I32 = Type::getInt32Ty(C);
    FunctionCallee RdFn, WrFn;
    auto *FT = FunctionType::get(Type::getVoidTy(C), {I32, I32, I32}, false);
    bool Changed = false;

    for (Function &F : M) {
      if (F.isDeclaration() || F.getName().starts_with("__fdiv_") ||
          F.getName().starts_with("fdiv_") || F.hasFnAttribute(Attribute::Naked))
        continue;
      SmallVector<Instruction *, 32> Work;
      for (Instruction &I : instructions(F)) {
        if (isa<LoadInst>(I) || isa<StoreInst>(I)) {
          if (I.isVolatile())
            Work.push_back(&I);
        } else if (I.isVolatile()) {
          warn(I, "volatile memcpy/atomic access is not recorded");
        }
      }
      for (Instruction *I : Work)
        Changed |= instrument(*I, M, FT, RdFn, WrFn);
    }
    return Changed ? PreservedAnalyses::none() : PreservedAnalyses::all();
  }

  bool instrument(Instruction &I, Module &M, FunctionType *FT,
                  FunctionCallee &RdFn, FunctionCallee &WrFn) {
    const DataLayout &DL = M.getDataLayout();
    bool IsLoad = isa<LoadInst>(I);
    Value *Ptr = getLoadStorePointerOperand(&I);
    // Volatile locals and globals live in RAM; the runtime would drop them
    // anyway, so do not pay for the call.
    const Value *Base = getUnderlyingObject(Ptr);
    if (isa<AllocaInst>(Base))
      return false;
    if (auto *GV = dyn_cast<GlobalVariable>(Base))
      if (!GV->isDeclaration())
        return false; // extern symbols may be linker-placed registers: keep

    Type *Ty = getLoadStoreType(&I);
    uint64_t Bits = DL.getTypeSizeInBits(Ty).getFixedValue();
    if (Ty->isAggregateType() || Ty->isVectorTy() ||
        (Bits != 1 && Bits != 8 && Bits != 16 && Bits != 32 && Bits != 64)) {
      warn(I, "volatile access of unsupported type is not recorded");
      return false;
    }

    LLVMContext &C = M.getContext();
    Type *I32 = Type::getInt32Ty(C);
    IRBuilder<> B(&I);
    if (IsLoad)
      B.SetInsertPoint(I.getNextNode());
    B.SetCurrentDebugLocation(I.getDebugLoc());
    // A call without a location in a function that has debug info is invalid IR.
    if (!I.getDebugLoc())
      if (DISubprogram *SP = I.getFunction()->getSubprogram())
        B.SetCurrentDebugLocation(DILocation::get(C, 0, 0, SP));

    Value *V = IsLoad ? static_cast<Value *>(&I)
                      : cast<StoreInst>(I).getValueOperand();
    Type *IntTy = Type::getIntNTy(C, Bits);
    if (V->getType()->isPointerTy())
      V = B.CreatePtrToInt(V, IntTy);
    else if (!V->getType()->isIntegerTy())
      V = B.CreateBitCast(V, IntTy);
    Value *Addr = B.CreatePtrToInt(Ptr, I32);

    FunctionCallee &Fn = IsLoad ? RdFn : WrFn;
    if (!Fn) {
      Fn = M.getOrInsertFunction(IsLoad ? "__fdiv_read" : "__fdiv_write", FT);
      if (auto *Callee = dyn_cast<Function>(Fn.getCallee()))
        Callee->addFnAttr(Attribute::NoUnwind);
    }
    auto Emit = [&](Value *A, Value *Val, unsigned Log2) {
      CallInst *Call = B.CreateCall(Fn, {A, Val, B.getInt32(Log2)});
      // A tail call or merged call would lose the source line.
      Call->setTailCallKind(CallInst::TCK_NoTail);
      Call->addFnAttr(Attribute::NoMerge);
    };
    if (Bits == 64) { // LDRD/STRD: two bus accesses, low word first
      Emit(Addr, B.CreateTrunc(V, I32), 2);
      Emit(B.CreateAdd(Addr, B.getInt32(4)),
           B.CreateTrunc(B.CreateLShr(V, 32), I32), 2);
    } else {
      Emit(Addr, B.CreateZExtOrTrunc(V, I32), Bits <= 8 ? 0 : Bits == 16 ? 1 : 2);
    }
    return true;
  }
};

} // namespace

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
  return {LLVM_PLUGIN_API_VERSION, "fdiv", "0.1", [](PassBuilder &PB) {
            // Last, so inlining is finished and lines refer to final code.
            PB.registerOptimizerLastEPCallback(
                [](ModulePassManager &MPM, OptimizationLevel) {
                  MPM.addPass(FdivPass());
                });
            PB.registerPipelineParsingCallback(
                [](StringRef Name, ModulePassManager &MPM,
                   ArrayRef<PassBuilder::PipelineElement>) {
                  if (Name != "fdiv")
                    return false;
                  MPM.addPass(FdivPass());
                  return true;
                });
          }};
}
