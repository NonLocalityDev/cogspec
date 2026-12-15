#ifndef UE5_MINIMAL_STUB_H
#define UE5_MINIMAL_STUB_H
#include <cstdint>
using int32 = std::int32_t;

#define UCLASS(...)
#define GENERATED_BODY()
#define UPROPERTY(...)
#define UFUNCTION(...)
#define GAMESAMPLE_API

#ifndef WITH_EDITORONLY_DATA
#define WITH_EDITORONLY_DATA 1
#endif
#ifndef WITH_EDITOR
#define WITH_EDITOR 1
#endif

template <typename T>
class TObjectPtr {
    T* Ptr = nullptr;
public:
    TObjectPtr() = default;
    TObjectPtr(decltype(nullptr)) : Ptr(nullptr) {}
    TObjectPtr(T* InPtr) : Ptr(InPtr) {}
    T* Get() const { return Ptr; }
};

template <typename T>
class TWeakObjectPtr {
    T* Ptr = nullptr;
public:
    TWeakObjectPtr() = default;
    TWeakObjectPtr(decltype(nullptr)) : Ptr(nullptr) {}
    T* Get() const { return Ptr; }
};

template <typename T>
class TSoftObjectPtr {
    const char* Path = nullptr;
public:
    TSoftObjectPtr() = default;
    TSoftObjectPtr(const char* InPath) : Path(InPath) {}
    const char* GetPath() const { return Path; }
};

class FString {
    const char* Data = "";
public:
    FString() = default;
    FString(const char* InStr) : Data(InStr) {}
    const char* Get() const { return Data; }
};

class UObject {};
class AActor : public UObject {};
class UDataAsset : public UObject {};
class UStaticMeshComponent : public UObject {};
class USkeletalMeshComponent : public UObject {};
class UAudioComponent : public UObject {};
#if WITH_EDITORONLY_DATA
class UBillboardComponent : public UObject {};
#endif

#endif
