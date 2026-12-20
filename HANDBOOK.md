# YAMO Unity Tools — 해설서

이 문서는 `com.yamo.unitytools` 패키지의 **전체 구조, 각 스크립트의 역할, 의존성, 수정 지점, 확장 방법**을 AI/사람 모두 빠르게 파악할 수 있도록 정리한 참고 문서다. 다른 컴퓨터·다른 프로젝트에서 AI를 활용해 이 패키지를 수정할 때 이 파일 하나만 읽히면 전체 맥락을 잡을 수 있도록 작성되었다.

---

## 1. 패키지 한눈에 보기

| 항목 | 내용 |
|---|---|
| 이름 | `com.yamo.unitytools` |
| 버전 | 0.10.14 (Deferred 앞머리 및 스텐실 그룹 검사) |
| 대상 | Unity 2021.3 이상. Runtime 부분은 빌드에 포함, Editor 부분은 에디터 전용 |
| 어셈블리 | 4개 — Runtime / Editor (코어) / Physics.Editor / Biped.Editor |
| 메뉴 루트 | `Tools/YAMO/...` |
| 단축키 | `6` 단독 (커스터마이즈 가능, Edit ▸ Shortcuts) — Master Hub 토글 |

### 0.10.14 — Deferred 앞머리와 스텐실 그룹 검사

Material And Texture Tool의 **선택한 아바타 · Deferred 스텐실 호환 적용**은 Alpha Modify 텍스처와 강도가 설정된 반투명 앞머리를 이름 또는 정면 투명화 옵션으로 감지한다. 해당 슬롯의 작업용 복사본에서 DepthOnly / DepthNormalsOnly를 끈다. 별도 그림자 패스는 기존 깊이 설정을 사용한다. Writer 또는 Reader가 없는 그룹은 경고를 표시하고 원본을 유지한다. 연결된 그룹만 Ref 범위와 사용 가능한 그룹 수를 검사한다.

적용 후 씬을 저장한다. 기존 보강 스크립트가 설치된 프로젝트는 패키지의 Tools~/NiloDeferred/Scripts와 Assets/NiloToonURP/YAMO_Custom/Scripts의 해당 파일도 함께 업데이트해야 한다.

### 0.10.13: NiloToon 빈 텍스처·백색 기능 정리

Material And Texture Tool 상단의 **선택한 아바타 · NiloToon 빈 텍스처 + 백색 기능 끄기**는 현재 선택한 루트의 Renderer(비활성 자식 포함)가 공유하는 NiloToon Character 머테리얼을 중복 없이 검사한다. 명시적으로 매핑된 기능의 텍스처가 모두 비어 있고 연결 색상의 RGB가 (1,1,1)일 때만 토글과 키워드를 끈다. Alpha는 판정에서 제외한다. 색상이 다르거나 색상 프로퍼티가 없는 기능은 유지한다. 검사 대상은 Base Map Stacking 1~10, MatCap 1/2·Color Replace·Additive, Emission, Specular, Generic RimLight 3D, Outline Tint, Shadow/Outline Color Override다. 변경 내역을 표시하며 한 번의 Undo로 되돌릴 수 있다. 공유 머테리얼을 사용하므로 같은 머테리얼을 참조하는 다른 오브젝트에도 반영된다. 자동 실행·일괄 변환·Smoothness 초기화는 하지 않는다.

### 0.10.12: 블렌드셰이프 인계 명세

아바타 추출 시 `YAMO_HiddenObjects.md`에 원본 스냅샷의 모든 블렌드셰이프 값을 기록한다. 비활성 메시와 0 값을 포함하며 베이크 중 초기화나 BlendShape 이식 옵션의 영향을 받지 않는다. 사람이 읽는 표와 `blendshape-weights-v1` TSV 코드블록을 함께 생성한다. TSV 열은 URI 이스케이프된 오브젝트명, 루트 기준 경로, 블렌드셰이프명, InvariantCulture 실수 값이다.

3ds Max의 최신 Apply Hidden Objects 스크립트는 숨김과 Morpher 값 적용을 함께 수행한다. 이름으로 채널을 매칭하고 누락·중복은 로그에 기록한다. 블렌드셰이프 구간이 없는 이전 문서는 숨김 처리만 지원한다. Max 스크립트는 Unity 패키지와 별도로 설치되므로 함께 갱신해야 한다. 기존 명세는 다시 추출해야 값이 추가된다.

### 0.10.11: Constraint Detector

Hub → Asset Checker → 검사도구 → **6. Constraint Detector**에서 루트를 지정하고 **Scan Constraints**를 누른다. 자동 실행·이식·활성화·오프셋 변경은 하지 않는다. 결과에서 오브젝트를 선택해도 지정한 루트와 결과는 유지된다. 변경 사항은 재검사해야 반영된다.

`Editor/Bones/ConstraintDetector.cs`는 비활성 자식을 포함하여 Unity `IConstraint`(Parent / Position / Rotation / Scale / Aim / LookAt)를 조회한다. 컴포넌트 Enabled, 오브젝트 활성 상태, Constraint Active, Locked, Weight, 소스별 참조·Weight를 표시하고 누락/루트 외부 소스를 알린다. Parent Constraint의 위치·회전 오프셋도 조회한다. 0 오프셋은 유효할 수 있으므로 오류로 단정하지 않는다.

VRChat SDK가 설치돼 있으면 `VRC.SDK3.Dynamics.Constraint` 네임스페이스의 Constraint도 하드 참조 없이 검출한다. VRC는 종류와 위치만 표시하며 소스·오프셋 상세는 Inspector에서 확인한다. Missing Script는 종류를 판별할 수 없다. `Tests/Editor/ConstraintDetectorTests.cs`는 Unity 6종, 비활성/Disabled, 누락·외부 소스, 오프셋 및 조회 전후 설정 불변성을 검증한다.

## 2. 폴더/파일 구조

```
Packages/com.yamo.unitytools/
├── package.json                                    ← 패키지 메타
├── HANDBOOK.md                                     ← 이 문서
├── YAMO.UnityTools.Editor.asmdef                   ← 코어 Editor asmdef (Runtime 참조)
├── Tests/Editor/BlendShapeCurveRemapperTests.cs  <- EditMode tests
├── Runtime/
│   ├── YAMO.UnityTools.Runtime.asmdef              ← 런타임 asmdef (제약 없음)
│   ├── BlendShapeLink/
│   │   └── BlendShapeLink.cs                       (MonoBehaviour, RequireComponent: SkinnedMeshRenderer)
│   └── YamoCam/
│       └── YamoCam.cs                              (MonoBehaviour, [ExecuteAlways])
└── Editor/
    ├── Internal/
    │   └── YamoDependencyDetector.cs               ← 외부 패키지 자동 감지 / define 주입
    ├── Animation/
    │   ├── FacialAnimationBaker.cs                 ← Tools/YAMO/Animation/Facial Animation Baker
    │   ├── ForearmHingeBaker.cs                    ← Tools/YAMO/Animation/Forearm Hinge Baker
    │   ├── MocapToBipedFbxPipelineWindow.cs        ← Tools/YAMO/Animation/Mocap to Biped FBX Pipeline (탭: OptiTrack / MMRP / FBX 애니메이션 설정)
    │   ├── MocapToBipedFbxPipeline.cs              ← Edit Mode 동기 파이프라인 (바인딩 → Hinge → Max FBX)
    │   ├── MocapToBipedFbxPlayModeRunner.cs        ← Play Mode 배치 러너
    │   ├── OptiTrackMotionBindingService.cs        ← 모션 FBX 바인딩 (OptiTrack 접두사 / MMRP 표준 본 이름)
    │   ├── FbxAnimationSetupService.cs             ← 클립 임포트 설정 (압축 Off · 클립명 · Root Bake)
    │   ├── BlendShapeCurveRemapper/
    │   │   ├── BlendShapeCurveRemapper.cs            <- exact binding discovery and remap core
    │   │   ├── BlendShapeCurveRemapperWindow.cs      <- Tools/YAMO/Animation/BlendShape Curve Remapper
    │   │   ├── README.md
    │   └── AnimBaker/
    │       ├── AnimClipCubicFitter.cs              ← Cubic Hermite curve fitter
    │       ├── AnimClipKeyReducer.cs               ← RDP/Cubic/Auto fit + 채널별 tolerance
    │       ├── AnimClipReducerWindow.cs            ← Tools/YAMO/Animation/Anim Clip Reducer (UI Toolkit)
    │       └── AnimYamlOptimizer.cs                ← .anim YAML 후처리 (정밀도 축소)
    ├── Assets/
    │   └── MaterialAndTextureCollectorWindow.cs    ← Tools/YAMO/Assets/Material And Texture Tool (3섹션 통합)
    ├── BlendShapeLink/
    │   └── BlendShapeLinkEditor.cs                 ← BlendShapeLink CustomEditor
    ├── Biped/
    │   ├── YAMO.UnityTools.Biped.Editor.asmdef     ← Biped 전용 asmdef (defineConstraints 게이트)
    │   ├── YamoToolHub.cs                          ← Tools/YAMO/⚡ Tool Hub (마스터 윈도우)
    │   └── BakeExport/
    │       ├── AvatarBakePipeline.cs               ← 베이크-임포트-마이그레이트-프리팹 오케스트레이션
    │       ├── AvatarBakePrefabWindow.cs           ← Tools/YAMO/Biped/Avatar Bake & Prefab Generator
    │       ├── AvatarScaleBakeUtility.cs           ← 루트 배율 베이크·원본 프리팹 옆 자동 저장
    │       ├── AvatarBakeFbxSetup.cs               ← 임포트·머티리얼 매핑·Bip001 Avatar FBX
    │       ├── AvatarBakeComponentMigration.cs     ← 선택적 NiloToon 컨트롤러 복사·내부 참조 재연결
    │       ├── AvatarBakePreUtilities.cs           ← 베이크 전 사전 정리 (중복이름·휴머노이드 리네임)
    │       └── YamoBoneNormalizer.cs               ← UniGLTF BoneNormalizer fork + 회전 보존 옵션
    ├── Bones/
    │   ├── HumanBoneRenamer.cs                     ← Tools/YAMO/Bones/Human Bone Renamer
    │   ├── YamoAssetChecker.cs                     ← Tools/YAMO/Bones/YAMO Asset Checker (3개 하위 탭·11섹션)
    │   └── YamoAssetCheckerCore.cs                 ← Asset Checker 코어 정적 헬퍼
    ├── Camera/
    │   ├── CameraCompositionWindow.cs              ← Tools/YAMO/Camera/Composition Overlay
    │   └── MainCameraScreenshotCapture.cs          ← Tools/YAMO/Camera/Capture Main Camera Screenshot
    ├── Physics/
    │   ├── YAMO.UnityTools.Physics.Editor.asmdef   ← Physics 전용 asmdef (defineConstraints 게이트)
    │   ├── AvatarMigrationCore.cs                  ← 마이그레이션 정적 코어 (Bake Pipeline 도 호출)
    │   └── AvatarPhysicsMigrator.cs                ← Tools/YAMO/Physics/Avatar Physics Migrator
    └── YamoCam/
        └── YamoCamEditor.cs                        ← YamoCam CustomEditor
```

## 3. 어셈블리 구조 (asmdef)

### 3-1. 4개 어셈블리

```
                                     ┌──────────────────────────┐
                                     │ YAMO.UnityTools.Runtime  │
                                     │ - 런타임 (빌드 포함)     │
                                     │ - 외부 참조 없음         │
                                     └────────────▲─────────────┘
                                                  │
            ┌─────────────────────────────────────┼─────────────────────────────┐
            │                                     │                             │
┌───────────┴───────────────┐  ┌──────────────────┴─────────────────┐  ┌────────┴─────────────────┐
│ YAMO.UnityTools.Editor    │  │ YAMO.UnityTools.Physics.Editor      │  │ YAMO.UnityTools.Biped     │
│ (루트 Editor asmdef)      │  │ - MagicaCloth2 + VRM 강타입 참조    │  │ .Editor                   │
│ - Editor 전용             │  │ - defineConstraints:                │  │ - Physics + UniGLTF +     │
│ - Runtime 참조            │  │   YAMO_HAS_MAGICACLOTH +            │  │   UniHumanoid + FBX 참조  │
│                           │  │   YAMO_HAS_VRM                      │  │ - 동일 defineConstraints   │
└───────────────────────────┘  └─────────────────────────────────────┘  └───────────────────────────┘
```

### 3-2. 어셈블리별 상세

| Asmdef | 위치 | platform | references | defineConstraints |
|---|---|---|---|---|
| `YAMO.UnityTools.Runtime` | `Runtime/` | (전체) | (없음) | (없음) |
| `YAMO.UnityTools.Editor` | 패키지 루트 | Editor | `YAMO.UnityTools.Runtime` | (없음) |
| `YAMO.UnityTools.Physics.Editor` | `Editor/Physics/` | Editor | `YAMO.UnityTools.Editor` + `MagicaClothV2` + `MagicaClothV2.Editor` + `VRM` | `YAMO_HAS_MAGICACLOTH`, `YAMO_HAS_VRM` |
| `YAMO.UnityTools.Biped.Editor` | `Editor/Biped/` | Editor | `YAMO.UnityTools.Editor` + `YAMO.UnityTools.Physics.Editor` + `MagicaClothV2(.Editor)` + `VRM` + `UniGLTF` + `UniHumanoid` + `Unity.Formats.Fbx.Editor` | `YAMO_HAS_MAGICACLOTH`, `YAMO_HAS_VRM` |

### 3-3. 네임스페이스 규칙

- Runtime: `YAMO.UnityTools`
- Editor: `YAMO.UnityTools.Editor`
- Internal infra: `YAMO.UnityTools.Editor.Internal`

> 일부 정책: 각 도구가 통일된 네임스페이스를 쓰도록 정리됨 (이전의 `Streamingle.AnimationTools`, `YAMO.BlendShapeLink` 등은 `YAMO.UnityTools[.Editor]` 로 통합).

## 4. 외부 의존성

### 4-1. 의존하는 외부 패키지

| 패키지 | 어셈블리명 | 용도 | 자동 감지 심볼 |
|---|---|---|---|
| MagicaCloth2 | `MagicaClothV2` | Avatar physics migration / cloth components | `YAMO_HAS_MAGICACLOTH` |
| UniVRM (0.x) | `VRM` | VRMSpringBone migration / Humanoid 생성 | `YAMO_HAS_VRM` |
| UniGLTF | `UniGLTF` | BoneNormalizer 베이스, Mesh extension | (Biped asmdef 강참조) |
| UniHumanoid | `UniHumanoid` | Humanoid Avatar 생성 (`AvatarDescription`) | (Biped asmdef 강참조) |
| Unity FBX Exporter | `Unity.Formats.Fbx.Editor` (`com.unity.formats.fbx`) | 베이크된 정규화 GameObject → FBX 출력 | (Biped asmdef 강참조) |

### 4-2. `YamoDependencyDetector` — 자동 감지 + define 주입

`Editor/Internal/YamoDependencyDetector.cs` 가 `[InitializeOnLoad]` 로 Unity 로드/리컴파일 직후 실행:

1. `AppDomain.CurrentDomain.GetAssemblies()` 로 현재 로드된 어셈블리 목록 스캔
2. 표에 정의된 `(어셈블리 이름, define 심볼)` 쌍 비교
3. 존재 O + define X → define 추가 / 존재 X + define O → define 제거
4. 변경된 경우 `PlayerSettings.SetScriptingDefineSymbols` 로 기록

```csharp
("MagicaClothV2", "YAMO_HAS_MAGICACLOTH"),
("VRM",           "YAMO_HAS_VRM"),
```

**다른 의존성을 추가하려면** `Detectors` 배열에 쌍을 추가하면 끝.

### 4-3. 게이팅 효과

| 환경 | YAMO.UnityTools.Editor (코어) | Physics.Editor | Biped.Editor |
|---|---|---|---|
| MagicaCloth + VRM 모두 있음 | ✅ 컴파일 | ✅ 컴파일 | ✅ 컴파일 |
| MagicaCloth만 있음 | ✅ | ❌ (전체 비활성) | ❌ |
| VRM만 있음 | ✅ | ❌ | ❌ |
| 둘 다 없음 | ✅ | ❌ | ❌ |

→ 코어는 무조건 동작. Physics/Biped 기능은 둘 다 있을 때만. asmdef 레벨에서 자동 처리되므로 코드 안에 `#if` 가드 불필요.

## 5. 각 스크립트 상세 해설

### 5-1. Runtime 컴포넌트

#### `Runtime/BlendShapeLink/BlendShapeLink.cs`
- **클래스**: `YAMO.UnityTools.BlendShapeLink` (MonoBehaviour, `[RequireComponent(typeof(SkinnedMeshRenderer))]`)
- **AddComponent 메뉴**: `YAMO/BlendShape Link`
- 특정 BlendShape 값 변화에 반응해 다른 BlendShape 값을 실시간 연동.
  - **Multiply 모드**: target 에 `(source × multiplier)` 기여, source 유지
  - **Override 모드**: target 에 기여 후 source 를 0 으로 리셋 (값 이전/swap)
- 같은 target 에 여러 규칙 적용 시 **Max 방식** 선택.
- 플레이 모드에서만 동작 (`LateUpdate`).
- **수정 포인트**: `LinkRule` 구조 / `LateUpdate()` 의 3단계 처리 로직.

#### `Runtime/YamoCam/YamoCam.cs`
- **클래스**: `YAMO.UnityTools.YamoCam` (MonoBehaviour, `[ExecuteAlways]`)
- **AddComponent 메뉴**: `YAMO/YAMO Cam`
- 카메라 컨트롤 4 모듈:
  - **Follow**: 타겟 평균 위치 추적 + 거리 기반 elasticity, axis 별 ratio. `positionOffset` 및 축 마스킹은 타겟 **로컬 공간** 기준 → 타겟을 회전시켜도 카메라와의 상대 위치 관계가 유지됨.
  - **LookAt**: 타겟 응시 + axis 별 회전 ratio
  - **Orbital**: 수평 360° 루프 + 수직 ping-pong (sine easing)
  - **Noise (Hand-held)**: Perlin 기반 위치/회전 떨림
- 에디트 모드에서도 동작 (`updateInEditMode` 토글, `EditorApplication.update` 후크 사용).
- **수정 포인트**: 각 `Apply*()` 메서드 / 보간 수식 (`Lerp` t 계산).

### 5-2. Editor 인프라

#### `Editor/Internal/YamoDependencyDetector.cs`
- `[InitializeOnLoad]` + `EditorApplication.delayCall` 로 초기화 타이밍 안전화.
- `Detectors` 배열이 "이 패키지는 이 define 이 주입되어야 한다" 의 single source of truth.
- **수정 빈도**: 새 외부 패키지 통합 시에만.

### 5-3. Editor / Animation

#### `Animation/FacialAnimationBaker.cs` — `Tools/YAMO/Animation/Facial Animation Baker`
- BlendShape 키 다수로 비대해진 페이셜 .anim 클립을, 캐릭터 독립 셸 하이어라키를 자동 생성한 뒤 Unity FBX Exporter 로 .fbx 출력 → 용량 축소.
- `EditorCurveBinding` 에서 path/component/blendshape 이름 역추적 → 임시 셸 GameObject → 임시 AnimatorController 래핑 → FBX Exporter 호출 → 임시 자산 정리.
- 결과 FBX 의 경로 바인딩이 원본 .anim 그대로라 **어떤 캐릭터에 올려도 동일 적용**.
- FBX Exporter 는 리플렉션으로 선택적 사용 — 없으면 에러 메시지 후 종료.
- **수정 포인트**: keyframe stride / include dictionary / 셸 생성 로직.

#### `Animation/MocapToBipedFbxPipelineWindow.cs` — `Tools/YAMO/Animation/Mocap to Biped FBX Pipeline` (단축키 `8`)
- 상단 `GUILayout.Toolbar` 탭 3개: **OptiTrack 파이프라인 / MMRP 파이프라인 / FBX 애니메이션 설정**. 파이프라인 탭은 큐를 따로 갖고 대상 Biped·출력·옵션은 공유.
- `MocapSourceFormat`(OptiTrack / MMRP)이 `MocapPipelineSettings.SourceFormat`으로 바인딩 서비스까지 전달됨. 큐에 넣을 때 `DetectSourceFormat`으로 다른 탭 파일을 걸러냄.
- `OptiTrackMotionBindingService`: OptiTrack은 `{접두사}_…` 테이블 + 스파인 강제 지정, MMRP는 `StandardHumanBoneNames` 정확 일치 매핑. 두 형식 모두 Eye/Jaw/UpperChest 제거(`RemapHumanBones`), `_T`/`_Backup` 생성 규칙은 공유.
- FBX 애니메이션 설정 탭은 예전 `FbxAnimSetupWindow`(단축키 `9`)를 통합한 것. 클립 설정 로직은 `FbxAnimationSetupService`로 분리되어 바인딩 서비스와 공유.
- **수정 포인트**: 새 소스 형식 추가 시 `MocapSourceFormat` 값 + `DetectSourceFormat` 규칙 + `BuildTPoseAvatar` 분기 + 창 탭 라벨.

#### `Animation/ForearmHingeBaker.cs` — `Tools/YAMO/Animation/Forearm Hinge Baker`
- Humanoid 클립의 Forearm 비-힌지 회전 제거 → Biped 단축 힌지와 호환되는 Generic 클립 생성.
- 알고리즘: 매 프레임 샘플링 → Forearm 힌지각 해석적 풀이 (Atan2) → UpperArm 최소 보정 → Hand 월드 회전 복원.
- 외부 의존성 없음.
- **수정 포인트**: `armTriplets` (다리 등 추가) / `axisVec` 결정부 / theta 풀이 임계값.

#### `Animation/BlendShapeCurveRemapper/` — `Tools/YAMO/Animation/BlendShape Curve Remapper`
- Reads `SkinnedMeshRenderer` `blendShape.*` bindings from an assigned AnimationClip, grouped by exact Mesh binding path.
- Select one Mesh track first, then one or more blend-shape properties. The exact `(path, propertyName)` pair prevents same-named properties on other Meshes from changing.
- Default mapping: `<= 10 -> 0`, `10..85 -> 0..20`, `>= 85 -> 100`; every threshold and output is configurable.
- Preserves key times, forces processed keys to unweighted Linear tangents, and supports copy output or Undo-enabled native `.anim` overwrite.

#### `Animation/AnimBaker/` — `Tools/YAMO/Animation/Anim Clip Reducer`
머슬 클립 압축 (4 파일):

| 파일 | 역할 |
|---|---|
| `AnimClipCubicFitter.cs` | Cubic Hermite curve fitter (Schneider 1990 기반). 양 끝 키의 tangent 를 LSQ 로 풀이, overshoot sub-sampling 으로 발산 방지 |
| `AnimClipKeyReducer.cs` | 핵심 reduce 엔진. RDP / Cubic / Auto (둘 다 돌려 byte 적게 나오는 쪽) 선택. 채널별 tolerance (Muscle/Spine/RootPos/RootRot/Generic). DropUnusedChannels (전체가 0 근처 머슬은 삭제). Resample. Pre-smoothing. |
| `AnimClipReducerWindow.cs` | UI Toolkit 기반 EditorWindow. 5 가지 quality preset (Lossless/Standard/Aggressive/High/Extreme/Custom). 정밀도/추가옵션/실험적 foldout. |
| `AnimYamlOptimizer.cs` | .anim YAML 후처리. value/inSlope/outSlope 유효숫자 축소, near-zero slope snap to 0, m_EditorCurves 제거 |

- **수정 포인트**: preset 값 (`ApplyQualityPreset`) / 채널 분류 (`ToleranceFor`/`IsRootChannel`/`IsSpineMuscle`).

### 5-4. Editor / Assets

#### `Assets/MaterialAndTextureCollectorWindow.cs` — `Tools/YAMO/Assets/Material And Texture Tool`
3 섹션 통합 (foldout):

1. **머테리얼/텍스처 관리**: Prefab 하위 머티리얼·텍스처 수집·중복 검출·복사·이동
2. **PSD → PNG 변환**: GUID 보존하며 PSD 를 PNG 로 일괄 변환 (메타 이식 + 원본 삭제)
3. **텍스처 리사이즈 (2048 초과)**: NormalMap 채널 왜곡 방지 (Default 타입 임시 변경 + sRGB false 강제), HDR→EXR 자동 변환
4. **Convert NiloToon**: 머티리얼 백업(`Assets/MaterialsBackup`) → NiloToon Auto setup(변환) → 텍스처 없는 활성 기능 정리. UI 만 담당, 로직은 `NiloToonConvertCore`.

- **검색 폴더 입력**: PSD → PNG 변환과 텍스처 리사이즈의 `검색 폴더` 슬롯에 Project 창의 `Assets` 또는 그 하위 폴더를 드래그해서 지정한다. 기존 `선택` 버튼으로도 폴더를 지정할 수 있다. 검색 폴더를 변경하거나 비우면 이전 스캔 목록과 결과 로그를 초기화하며, 유효한 폴더가 없으면 스캔 버튼이 비활성화된다. 파일과 `Packages` 폴더는 검색 대상으로 받지 않는다.

#### `Assets/NiloToonConvertCore.cs`
- 정적 API: `ConvertAvatar(root)`(백업→변환→정리), `CleanupOnly(root)`, `LoadBackupSet(folder, out error)`, `RestoreFromBackup(BackupSet)`, `IsSupported`/`InstalledNiloToonVersion`/`IsVersionSupported(text)`. 결과는 `Result.ToText()`.
#### `Assets/LilToonMainColorBaker.cs`
- `ConvertAvatar(root, bakeLilToonMainColor = true)` 가 **백업 後·Auto setup 前**에 호출. lilToon 의 메인 컬러(`_Color`)·`_MainTexHSVG`·그라디언트 맵을 메인 텍스처에 굽고 머티리얼을 색=흰색/HSVG 기본값으로 되돌린다(lilToon 인스펙터 [굽기] 의 헤드리스 재현).
- 이유: lilToon `_Color` 는 `[lilHDR]`(Unity 는 sRGB 로 보고 리니어 변환), NiloToon `_BaseColor` 는 `[HDR]`(변환 없음) → 같은 값을 옮기면 NiloToon 에서 밝고 탁해진다. HSVG 는 구현이 다르고 그라디언트는 NiloToon 이 옮기지 않는다.
- lilToon 을 **하드 참조하지 않는다** — 베이커 셰이더를 이름(`Hidden/ltsother_baker`)으로만 찾고, 렌더 경로는 `lilToonInspector.RunBake`(기본 RenderTexture → ReadPixels)와 동일하게 재현. 셰이더가 없으면(=lilToon 미설치) 로그만 남기고 건너뛴다. lilToon 이 베이커 셰이더의 프로퍼티 이름을 바꾸면 여기서 깨지므로 lilToon 업데이트 후 색 굽기 결과를 한 번 확인할 것(개발 기준 lilToon 2.3.2).
- 원본 텍스처는 덮어쓰지 않음(`<텍스처>_Baked.png` 신규, 임포트 설정 복사, PNG/JPG 는 원본 파일 바이트를 직접 읽어 임포트 크기·압축 영향 배제). 같은 텍스처+같은 설정은 결과 공유. 텍스처 없는 머티리얼은 4×4 단색 텍스처. 실패 시 해당 머티리얼 무변경. `YAMO_MaxMainTextureMap.tsv` 행 갱신/추가. 메인 레이어만 굽는다(2nd/3rd·데칼 제외).

- **이미 NiloToon 이면 무동작**: `IsAlreadyNiloToon(root)`(참조 `.mat` 전부 NiloToon_Character). `ConvertAvatar` 는 이 경우 백업·변환·정리 없이 `AlreadyNiloToon=true` 로 반환하고, UI 는 안내 + Convert 버튼 비활성. 혼합 아바타에서는 **이번에 새로 변환된 머티리얼만 정리**하고 원래 NiloToon 이던 것은 `UntouchedNilo` 로 남긴다(손으로 조정한 Smoothness 등을 초기화하지 않기 위함). 이 보호를 없애지 말 것 — 전체 정리는 `CleanupOnly` 로 명시 실행.
- **버전 게이트**: `MinimumNiloToonVersion = "0.17.14"`(개발·검증 버전). NiloToon `package.json`의 version 을 읽어(`PackageInfo.FindForAssembly` → 실패 시 asmdef 위치에서 상위로 탐색) 미만/미설치/확인 불가면 `IsSupported == false` → 윈도우가 섹션 4 를 **아예 그리지 않는다**. NiloToon 쪽 API·프로퍼티 이름이 바뀌어 최소 버전을 올려야 하면 이 상수만 수정.
- **백업은 이동 가능**: 맵 파일(`_YAMO_MaterialBackupMap.tsv`, v2)에 원본 GUID·백업 GUID·백업 파일명·당시 원본 경로를 기록. 백업 폴더 생성 시 그 안에 TSV 를 남기고, **복구는 사용자가 백업 폴더를 선택 → 그 폴더의 TSV 를 읽는 방식**(`LoadBackupSet`; 자동 검색 없음, UI 는 폴더 경로가 바뀔 때만 TSV 를 다시 읽도록 캐시). 백업 머티리얼은 선택한 폴더 안의 파일명 우선(폴더를 복제해 GUID 가 달라져도 동작) → 백업 GUID, 원본 머티리얼은 GUID 우선 → 기록된 경로. 백업 위치를 경로로 하드코딩하는 코드를 다시 넣지 말 것.
- NiloToon 은 **리플렉션으로만** 접근(`NiloToon.NiloToonURP.NiloToonEditorPerCharacterRenderControllerCustomEditor.AutoSetupCharacterGameObject(GameObject,bool,bool)`) — asmdef 하드 참조/define 불필요. 미설치 시 UI 에 경고만 표시.
- 정리 대상은 `BuildFeatures()` 의 데이터 테이블(토글 프로퍼티 + 키워드 + 판정 텍스처). NiloToon 은 LWGUI `[Main(group, KEYWORD)]` 구조라 **토글 float 과 키워드를 반드시 함께** 꺼야 한다. 기능을 추가/제외하려면 이 테이블만 수정. `Feature.KeepIfColorNotBlack`(현재 Emission=`_EmissionColor`)이 지정된 기능은 텍스처가 없어도 그 색이 검정이 아니면 유지한다 — 맵 없이 색만으로 발광시키는 정상 사용을 끄지 않기 위함(사용자 확정).
- Smoothness 그룹은 끌 수 없어 `Shader.GetPropertyDefault*Value` 로 셰이더 선언 기본값을 읽어 초기화(하드코딩 아님).

- 외부 의존성 없음. `AssetDatabase`, `TextureImporter` 기반.
- **수정 포인트**: 각 섹션은 private 메서드 뭉치로 분리. UI 진입점은 `DrawGUI()` 의 `secNFoldout`.

### 5-5. Editor / Bones

#### `Bones/HumanBoneRenamer.cs` — `Tools/YAMO/Bones/Human Bone Renamer`
- Unity Humanoid 표준 본 이름 (`Hips`, `LeftUpperArm` 등) 으로 자동 rename + 사후 진단.
- **UpperChest 우회**: 표준 `UpperChest` 가 아닌 `Chest_Secondary` 로 명명 → Unity 자동 매핑이 슬롯을 비워두게 유도.
- **Pre-flight 체크**: Spine→Neck, Chest→Head 의 chain intermediates 검사. 정상 ≤ 2, 그보다 크면 mocap 등 비정상 chain 으로 판단 → 중단 + 팝업.
- **사후 진단**: Spine/Chest 이름 카운트 (각 1 이어야 정상), LeftToes/RightToes 검출 여부 → 팝업.
- 3ds Max Biped 매핑 (`bipedMapping`), Mixamo 등 자동 인식.

#### `Bones/YamoAssetChecker.cs` — `Tools/YAMO/Bones/YAMO Asset Checker`
**3개 하위 탭·11개 섹션**. 이전의 `ObjectNameModifier` / `MissingScriptRemover` / `FindMissingBones` / `FindUnusedBones` 가 모두 흡수됨.

- **네이밍 도구**: 1번 Object Name Tools, 2번 Duplicate Names.
- **검사도구**: 1번 Missing / Disabled Scripts, 2번 Smart Empty Object Cleaner, 3번 Inactive Object Finder, 4번 Boneless SMR Fixer, 5번 FBX Material Slot Check.
- **부가 도구**: 1번 Unused Bones, 2번 Missing Bones, 3번 Humanoid Bone Extractor, 4번 Magica Collider Symmetry Fixer.
- 하위 탭 버튼은 스크롤 바깥에 고정하며, 각 분류의 스크롤 위치와 도구 입력/결과를 유지한다. 섹션 번호는 각 탭에서 1부터 시작하며, 폴드아웃은 유지한다. Hub와 독립 창에 동일하게 적용된다.

| 섹션 | 기능 |
|---|---|
| 네이밍 도구 1. Object Name Tools | Prefix/Suffix, Remove first/last char, Spaces→Underscore, Sort children, Humanoid scale check (Selection 기반) |
| 네이밍 도구 2. Duplicate Names | 트리 내 중복 이름 검출 + 자동 리네임 (`_1`, `_2`...) |
| 부가 도구 1. Unused Bones | 어떤 SMR 도 참조 안 하는 Transform 검출 + Selection 으로 추가. 부분문자열 / Magica / VRMSpringBone 컴포넌트 제외 옵션 |
| 검사도구 1. Missing / Disabled Scripts | Missing MonoBehaviour 카운트/제거, Disabled MonoBehaviour 제거 |
| 부가 도구 2. Missing Bones (SMR) | 씬/Selection 의 SkinnedMeshRenderer 의 `bones[i] == null` 또는 rootBone null 검출 |
| 부가 도구 4. Magica Collider Symmetry Fixer | Biped 변환 아바타에서 MagicaCloth2 콜라이더의 Automatic 시메트리가 반대편 본을 못 찾는 문제 수정 — 팔/다리 Primary 본 아래 콜라이더 중 Symmetry Target 이 비었거나 Biped 본인 것을 찾아 `X_Symmetry` + 반대편 Primary 본으로 설정(SerializedObject 접근, MagicaCloth2 하드 참조 없음). API: `ScanMagicaSymmetryTargets`, `FixMagicaSymmetryTargets` |
| 검사도구 4. Boneless SMR Fixer | bones/bindposes 가 0개인 SMR(블렌드셰이프만 있는 소품 등 — FBX/VRM 익스포트 시 메시 소실) 검출. FIX: SMR 과 같은 부모·같은 로컬 트랜스폼에 `<이름>_Bone` 생성 + 100% 스키닝한 메시 사본(`<메시>_Skinned.asset`, 원본 메시 옆)으로 교체. API: `ScanBonelessSmrsInScene/Children`, `FixBonelessSmrs` |

#### `Bones/FbxMaterialSlotChecker.cs`
- Asset Checker와 Avatar Bake가 공유하는 읽기 전용 FBX 머티리얼 슬롯 사전 검사.
- 사용: Asset Checker → 검사도구 → 5. FBX Material Slot Check → Target Root 지정 → Scan Material Slots.
- 비활성 자식을 포함한 MeshRenderer/SkinnedMeshRenderer를 검사하고 경로, Renderer/메시 참조, Materials/SubMeshes 수, 원인, 해결 방법을 표시한다.
- Materials 수가 SubMeshes 수보다 부족할 때 베이크 차단 오류로 처리한다. 초과 슬롯은 마지막 서브메시에 대한 추가 드로이므로 정상 통과시킨다.
- 메시 누락, 빈 서브메시, 기본 슬롯의 비어 있는 재질/같은 재질 반복 사용은 경고한다. 추가 슬롯의 중복/null은 기본 슬롯 경고 대상으로 삼지 않는다.
- 예: 서브메시 1개에 재질 2개를 연결한 앞머리는 정상이다. Avatar Bake가 FBX에는 기본 1개만 내보내고 최종 프리팹에서 원본 2개를 복원한다. 이 처리를 위해 원본 면을 복제하거나 슬롯을 삭제할 필요가 없다.
- 수정 후 다시 Scan한다. 실제 FBX 내보내기/재임포트 검사가 아니므로 모든 임포터별 슬롯 변화를 보장하지 않는다.
- API: `FbxMaterialSlotChecker.Scan(root)` → `Report.RendererCount / Issues / HasErrors`.

#### `Bones/AvatarBakeMaterialSlots.cs`
- `GetBaseMaterials`는 기본 슬롯만 복사하여 FBX 베이크에 전달하고 원본 배열을 변경하지 않는다.
- `RestoreOverlays`는 snapshot과 transform map으로 최종 렌더러를 찾아 원본 전체 배열을 순서/중복/null까지 복원한다. 기본 서브메시 구조가 달라졌으면 임의로 추측하지 않고 중단한다.
- 저장되지 않은 추가 Material은 프리팹의 영구 참조로 보존할 수 없으므로 출력 전에 거부한다.
- 머티리얼의 Queue/Stencil/Blend/Alpha/텍스처 설정은 수정하지 않는다.

#### `Bones/YamoAssetCheckerCore.cs`
- 위 5 섹션이 호출하는 정적 헬퍼 모음 (UI 무관 순수 로직).
- API: `FindDuplicateNames`, `AutoRenameDuplicates`, `FindHumanoidBonesWithNonOneScale`, `FindUnusedBones`, `CountScripts/RemoveMissingScripts/RemoveDisabledScripts/RemoveAllScripts`, `CheckMissingBonesInScene/Children` + nested type `MissingBoneResult`, `UnusedBoneOptions`.

### 5-6. Editor / Physics (게이트: MagicaCloth + VRM)

#### `Physics/AvatarMigrationCore.cs`
**마이그레이션 정적 코어** (Physics asmdef 안에 거주, Biped Pipeline 도 이 코어를 호출).

API:
- `ValidateNoDuplicateNames(root, log) → bool`
- `BuildBoneMap(source, target, log) → Dictionary<Transform, Transform>` (1순위 Humanoid, 2순위 이름 기반)
- `MigrateColliders(srcRoot, targetRoot, boneMap, log)` — Magica 3종 + VRMSpringBoneColliderGroup. **콜라이더 GO 의 월드 포즈 보존 트릭**: `Object.Instantiate(src.gameObject, src.position, src.rotation)` + `SetParent(parent, true)` — 본 회전이 베이크로 바뀌어도 부착 위치 유지.
- `MigrateMagicaCloth` / `MigrateVRMSpringBone` — 한 GameObject 에 여러 인스턴스 케이스 보존 (clearedDsts HashSet 으로 재실행 누적 방지)
- `MigrateActiveStates(boneMap, log)` — 매핑된 모든 쌍의 `activeSelf` 적용
- `MigrateConstraints(srcRoot, boneMap, log)` — Unity 빌트인 6종 (`PositionConstraint` 등). **좌표계 드리프트 회피 정책**: sources + 각 weight + overall weight + flags 만 복사. offset/rest/aim/up vectors 등은 미복사 (AddComponent 시 자동 캡처되는 기본값 사용).
- `MigrateBlendShapes` — name-based 매칭 (인덱스 X)
- `IMigrationLog` 인터페이스 + `DebugMigrationLog` 기본 구현

#### `Physics/AvatarPhysicsMigrator.cs` — `Tools/YAMO/Physics/Avatar Physics Migrator`
- 위 `AvatarMigrationCore` 를 호출하는 EditorWindow.
- 추가 편의 기능: Analyze (이름 매칭률·중복·컴포넌트 수 집계), Auto Create MagicaCloth PreBuild Data, Collider Cleanup (선택 객체 하위 콜라이더 일괄 삭제, 본 보호), BlendShape 리셋 등.

### 5-7. Editor / Biped — Avatar Bake & Prefab Pipeline (게이트: MagicaCloth + VRM)

#### Warudo 출력과 메인 Deferred+ 적용의 책임 경계 (2026-11-23)

- **Warudo / Avatar Bake**: 베이크·정규화에 필요한 변환을 수행하면서 원본의 렌더링 구조를 최종 프리팹에 보존한다. 기본/추가 머티리얼 슬롯과 순서, 원본 Material/Texture 참조, Stencil/Alpha/Blend 및 상대 Queue, 지원하는 Nilo 컨트롤러 설정과 내부 참조가 보존 대상이다.
- **메인 프로젝트**: 받은 원본 데이터를 기준으로 Deferred+에 맞게 해석·보강한다. Queue 이동, Stencil ID 조정, 앞머리 깊이 및 캐릭터 마스크 보강은 메인의 `Assets/NiloToonURP/YAMO_Custom/`에서 처리한다. Warudo Bake에 메인 전용 보강 컴포넌트나 Renderer Feature 의존성을 넣지 않는다.
- **전달 단위**: 최종 프리팹과 참조 에셋이다. FBX만 전달하면 Renderer의 추가 슬롯을 표현할 수 없다. 메인의 보강 결과를 원본 출력 머티리얼에 역으로 덮어쓰지 않는다.
- **검증 분리**: Warudo에서는 원본 구조 및 Forward 결과 보존을 검사한다. 메인에서는 같은 입력을 보강한 Deferred+ 결과를 따로 검사한다. 한쪽의 통과로 다른 쪽의 렌더링 검증을 대신하지 않는다.
- **현재 범위**: 솜주먹의 추가 슬롯 방식은 Full Pipeline/프리팹 재불러오기/시각 비교로 확인했다. 메인 신규 프리팹에 대한 보강 자동 설정은 별도 구현 대상이며, 이 출력 보존 패치가 자동으로 제공하지 않는다. 임의의 모든 원본 컴포넌트 구조를 보존한다고 확장 해석하지 않는다.



#### `Biped/YamoToolHub.cs` — `Tools/YAMO/⚡ Tool Hub`
**마스터 윈도우 — 4개 탭**:

| 탭 | 임베드 도구 | 방식 |
|---|---|---|
| Avatar Bake & Prefab | Avatar Bake / Biped Converter / Biped Deconverter / Scale Bake | 1~4번 하위 탭, 선택 도구만 DrawGUI() 임베드 |
| Material & Texture | `MaterialAndTextureCollectorWindow` | DrawGUI() 임베드 |
| Asset Checker | `YamoAssetChecker` | DrawGUI() 임베드 |
| Animation | FacialAnimationBaker, ForearmHingeBaker, AnimClipReducerWindow | Launcher (별도 창 열기) — UI Toolkit 기반 도구 포함이라 IMGUI 임베드 곤란 |

- **Avatar Bake 하위 탭**은 내용의 스크롤 바깥에 고정된다. 각 도구는 입력값과 스크롤 위치를 별도로 유지하고, Converter/Deconverter는 결과뿐 아니라 전체 내용을 스크롤한다.
- **단축키**: `[Shortcut]` 어트리뷰트로 Unity ShortcutManager 등록. 기본값 `6` 단독, 식별자 `YAMO/Open Tool Hub`. `Edit ▸ Shortcuts` 에서 자유 재할당.
- 임베드 도구는 `ScriptableObject.CreateInstance<T>()` 로 비표시 인스턴스 생성 → public `DrawGUI()` 호출.
- **확장 방법**: 새 도구 추가 시 도구의 `OnGUI` 본체를 `public void DrawGUI()` 로 분리, `Tab` enum + `TabLabels` + 인스턴스 필드 + `OnEnable/OnDisable` + switch 분기 5 곳 추가.

#### `Biped/BakeExport/AvatarBakePrefabWindow.cs` — `Tools/YAMO/Biped/Avatar Bake & Prefab Generator`
풀 파이프라인 EditorWindow. 사전 정리(Pre-Bake Utilities) 섹션 + 출력 옵션 + 마이그레이션 카테고리 + 파이프라인 옵션 + 회전 보존 + Run 버튼.

UI 구성:
- **Avatar Root** (GameObject)
- **Pre-Bake Utilities** — Find Duplicate Names, Auto-Rename Duplicates, Rename to Unity Humanoid Standard
- **Output**: FBX Path + Prefab Path (자동 채움 = `Assets/{name}/{name}.fbx`/.prefab)
- **Avatar Mode**: Auto / Humanoid / Generic, Force T-Pose
- **Rotation Preservation**: Preserve All Rotations (기본 ON) + By Name Substring (옵션)
- **Migrate**: Active States / BlendShapes / Physics / Constraints (각 토글)
- **Pipeline Options**: Validate Unique Names, Zero BlendShapes Before Bake, Restore Source After Bake, Update When Offscreen (Prefab)
- **Log Panel** + Clear Log

#### `Biped/BakeExport/AvatarBakePipeline.cs`
정적 오케스트레이터. 시퀀스:

```
1) Pre-flight: 중복 이름 + 기본 머티리얼 슬롯 부족 + 추가 Material의 영구 에셋 여부 검사
2) Snapshot — opt.Source 를 Object.Instantiate → "{name}__OriginalState" (씬 보존, source-of-truth)
   prefab instance 면 UnpackPrefabInstance 처리
3) Activate-All on live source — 비활성 자식 누락 방지
4) Zero BlendShape weights — BoneNormalizer.BakeMesh 가 현재 포즈를 rest 로 굽는 버그 회피
5) (옵션) T-Pose enforce
6) Bake — YamoBoneNormalizer.Execute (NormalizeOptions: 회전 보존 정책), 기본 머티리얼 슬롯만 FBX용으로 사용
7) Export FBX — ModelExporter.ExportObject (UseMayaCompatibleNames=false 점 보존, Format=Binary)
7.5) Auto/Humanoid + Bip001 본이 있으면 동일 베이크 결과에서 본만 추출한 _Avatar.fbx 생성
8) (옵션) Restore source — snapshot 기준 lockstep 으로 active state + BlendShape weight 되돌림
9) Import + AvatarBakeFbxSetup — Read/Write + Legacy Blend Shape Normals ON, 원본 머티리얼 매핑
   Bip001 Avatar가 있으면 본체 FBX는 Copy From Other Avatar, 프리팹 Animator는 해당 Avatar를 직접 참조
10) Instantiate FBX → targetInstance 씬 배치
11) BuildBoneMap(snapshot → targetInstance)
12) Migrate (snapshot 을 source-of-truth):
    - Active States  ← MigrateActiveStates
    - BlendShape weights  ← MigrateBlendShapes
    - Physics  ← MigrateColliders + MigrateMagicaCloth + MigrateVRMSpringBone
    - Constraints  ← MigrateConstraints
    - 추가 머티리얼 슬롯 ← snapshot 원본 배열을 최종 Renderer에 복원
    - NiloToonPerCharacterRenderController (원본에 있을 때만) ← 설정·활성화 상태·내부 참조 복사
13) (옵션) updateWhenOffscreen = true 일괄 적용
14) PrefabUtility.SaveAsPrefabAsset (덮어쓰기)
```

진행률은 `EditorUtility.DisplayProgressBar` 로 표시. 성공 시 snapshot/targetInstance는 정리하고, 실패 시 진단용으로 남긴다. Restore Source After Bake가 켜져 있으면 실패 경로에서도 원본 활성화 상태와 BlendShape 가중치를 복원한다.

#### `Biped/BakeExport/AvatarScaleBakeUtility.cs` — 4. Scale Bake
- 씬의 프리팹 인스턴스 루트에 양수·균일 배율을 적용한 뒤 지정한다. 예: Scale (0.9, 0.9, 0.9).
- 연결된 원본 프리팹 폴더에 `원본이름_scale_0.9.fbx`와 `.prefab`을 저장한다. 씬에서 바꾼 이름 대신 실제 프리팹 파일명을 사용하며 Variant도 지원한다.
- 임시 복사본에서 전체 파이프라인을 실행한다. 루트 localScale만 사용하므로 부모의 배율이나 씬 배치가 결과에 섞이지 않으며, 원본은 유지되고 결과 Scale은 (1, 1, 1)이 된다.
- 숨김 오브젝트 명세도 `원본이름_scale_0.9_HiddenObjects.md`로 분리한다. 기존 FBX/프리팹/Avatar FBX를 덮어쓸 때는 경로를 보여주고 확인한다.

#### `Biped/BakeExport/AvatarBakeFbxSetup.cs`
- 모든 출력 FBX의 Read/Write와 Legacy Blend Shape Normals를 활성화한다. Unity 2021의 Legacy 옵션은 SerializedObject로 접근한다.
- 본체 FBX는 원본 렌더러/슬롯에 연결된 영구 Material 자산을 AddRemap으로 매핑한다. 슬롯 수 불일치나 모호한 매핑은 오류로 중단한다. 이전 Material Import: None 옵션은 제거했다.
- Auto/Humanoid 모드에서 Bip001 본이 있으면 `이름_Avatar.fbx`를 생성한다. Bip001 이름의 본과 필요한 부모 Transform만 복사하며, 메시/렌더러/기타 컴포넌트는 포함하지 않는다.
- 원본 Humanoid의 Bip001 매핑을 우선 보존하고 이름 매핑으로 보완한다. 필수 본과 생성된 Avatar의 유효성을 검사하며, 본체 FBX와 프리팹에서 이 Avatar를 사용한다. Generic 모드나 Bip001이 없는 아바타는 기존 단일 FBX 흐름을 유지한다.
- 일부 입력 메시의 smoothing group이 없으면 Legacy Blend Shape Normals 계산 경고가 발생할 수 있다.

#### `Biped/BakeExport/AvatarBakeComponentMigration.cs`
- 원본 루트/자식의 NiloToonPerCharacterRenderController만 조건부 복사한다. NiloToon 어셈블리 하드 참조를 추가하지 않는다.
- 직렬화된 설정과 enabled 상태를 복사하고, Head/Bounds/Renderer 등 내부 참조를 대상 계층으로 재연결한다. 외부 자산 참조는 유지한다.
- 대상에 없는 내부 컴포넌트 참조는 임시 snapshot을 가리키지 않도록 비우고 경고한다. 반복 호출 시 컴포넌트를 중복 추가하지 않는다.

#### `Biped/BakeExport/AvatarBakePreUtilities.cs`
베이크 직전 정리용 정적 헬퍼:
- `FindDuplicateNames` / `AutoRenameDuplicates`
- `GetHumanBones(target)` — Animator 1순위 + Biped 이름 fallback
- `RenameToUnityHumanoidNames(target) → HumanoidRenameReport`
  - `HumanoidRenameReport`: Aborted, AbortReason, SpineToNeckIntermediates, ChestToHeadIntermediates, RenamedCount, BonesDetected, SpineCount, ChestCount, HasUpperChest, UpperChestRenamedToSecondary, LeftToesDetected, RightToesDetected
  - **Pre-flight**: Spine→Neck, Chest→Head intermediates ≤ 2 검사. 초과 시 abort (mocap 5-spine, 2-neck 등 비정상 chain 차단)
  - **UpperChest 우회**: 표준 `UpperChest` 대신 `Chest_Secondary` 로 명명
- 상수 `UpperChestReplacementName = "Chest_Secondary"`, `MaxChainIntermediatesNormal = 2`

#### `Biped/BakeExport/YamoBoneNormalizer.cs`
**UniGLTF `BoneNormalizer` 의 fork**. 위치: `Assets/External/UniGLTF/Runtime/MeshUtility/BoneNormalizer.cs` 가 원본.

주요 차이:
- `NormalizeOptions { PreserveAllRotations, RotationFilter }` 추가
- `CopyAndBuild` 에서 필터 통과 시 `dstChild.transform.rotation = child.rotation` 으로 회전 보존
- `NormalizeSkinnedMesh` 에서 SMR 의 회전이 보존되면 mesh ApplyMatrix 의 `m` 을 identity (회전 보정 생략, BlendShape delta 도 자동으로 회전 미적용)
- `NormalizeNoneSkinnedMesh` 에서 회전 보존 시 `Matrix4x4.Scale(lossyScale)` 만 mesh 에 적용

스케일은 항상 (1,1,1) 로 정규화. 회전은 옵션에 따라 보존.

### 5-8. Editor / 그 외 Custom Editors

#### `BlendShapeLink/BlendShapeLinkEditor.cs`
- `BlendShapeLink` 의 CustomEditor.
- 검색 가능한 dropdown (Unity AdvancedDropdown) 으로 BlendShape 인덱스 선택.
- LinkRule 별 사용자 친화적 인스펙터 (▲▼ 순서 변경, X 삭제, Mode/Multiplier).

#### `YamoCam/YamoCamEditor.cs`
- `YamoCam` 의 CustomEditor.
- 4 섹션 (Follow / LookAt / Orbital / Noise) 별 활성 토글 + 옵션. 활성 모듈만 펼쳐 표시.

### 5-9. Editor / Camera

#### `Camera/MainCameraScreenshotCapture.cs` — `Tools/YAMO/Camera/Capture Main Camera Screenshot`
- 에디트 모드에서 `Camera.main` 이 보는 화면을 즉시 PNG 로 저장.
- Game View 해상도를 리플렉션으로 읽고, 실패하면 카메라 pixel size → 1920×1080 순서로 fallback.
- 저장 위치: 프로젝트 루트 `Assets/Screenshots/{Scene}_{Camera}_{yyyyMMdd_HHmmss}.png`.
- ShortcutManager 항목: `YAMO/Capture Main Camera Screenshot` — 기본 키 없음, `Edit ▸ Shortcuts` 에서 원하는 핫키 지정.
- Unity 2021.2 이상에서는 Scene View Overlay `YAMO Camera` 에 `Shot` 버튼을 등록.

## 6. 공통 컨벤션

- **네임스페이스**: 런타임 = `YAMO.UnityTools` / 에디터 = `YAMO.UnityTools.Editor` / 비공개 = `YAMO.UnityTools.Editor.Internal`
- **MenuItem 경로**: `Tools/YAMO/<카테고리>/<기능명>` (마스터 Hub 는 `Tools/YAMO/⚡ Tool Hub`)
- **AddComponent 메뉴**: `YAMO/<컴포넌트명>`
- **파일명 = 주 클래스명**. 파일에는 주 클래스 하나만 둠을 원칙.
- **외부 의존성 접근 원칙**:
  - 코어 (`YAMO.UnityTools.Editor`) 는 외부 패키지 직접 참조 금지. 리플렉션 (`typeof(T).Name == "..."`) 우선.
  - 강타입 API 가 꼭 필요하면 별도 게이트 asmdef (Physics / Biped) 로 격리 + `defineConstraints` 로 조건부 컴파일.
  - `using MagicaCloth2;` / `using VRM;` 같은 직접 import 는 게이트 asmdef 안에서만.
- **Hub 임베드 패턴**: 새 IMGUI 도구를 Hub 에 통합하려면 `OnGUI()` 본체를 `public void DrawGUI()` 로 분리.

## 7. 자주 하는 확장 작업 템플릿

### 7-1. 새 메뉴 툴 추가 (외부 의존성 없음, 코어 영역)

```csharp
// Editor/Bones/NewTool.cs
using UnityEditor;
using UnityEngine;

namespace YAMO.UnityTools.Editor
{
    public class NewTool : EditorWindow
    {
        [MenuItem("Tools/YAMO/Bones/New Tool")]
        public static void Open() => GetWindow<NewTool>("New Tool");

        private void OnGUI() => DrawGUI();
        public void DrawGUI() { /* ... */ }   // ← Hub 임베드 대비
    }
}
```

### 7-2. 새 외부 패키지 의존성 추가

1. `YamoDependencyDetector.Detectors` 에 `(어셈블리명, define)` 추가.
2. 신규 폴더 + 별도 asmdef 분리:
   ```
   Editor/FinalIK/
   ├── YAMO.UnityTools.FinalIK.Editor.asmdef
   │   - references: [YAMO.UnityTools.Editor, FinalIK]
   │   - defineConstraints: [YAMO_HAS_FINALIK]
   └── YourFinalIKTool.cs
   ```
3. 파일 내부 `#if` 가드 불필요 (asmdef 가 조건부 컴파일 담당).

### 7-3. 새 런타임 컴포넌트 추가

1. `Runtime/YourFeature/YourComponent.cs` — namespace `YAMO.UnityTools`.
2. 필요 시 CustomEditor 는 `Editor/YourFeature/YourComponentEditor.cs` — namespace `YAMO.UnityTools.Editor`, `using YAMO.UnityTools;`.

### 7-4. 새 Hub 탭 추가

`YamoToolHub.cs` 에서:
1. `Tab` enum 에 항목 추가
2. `TabLabels` 배열에 표시 이름 추가
3. 인스턴스 필드 (`private MyWindow _myInstance`) 추가
4. `OnEnable` / `OnDisable` 에 생성/해제 라인 추가
5. `OnGUI` switch 에 `case Tab.MyTab: _myInstance.DrawGUI(); break;` 추가

해당 도구가 UI Toolkit (`CreateGUI`) 기반이면 launcher 로 (`DrawAnimationTab` 패턴 참고).

## 8. 트러블슈팅

| 증상 | 원인 / 해결 |
|---|---|
| `The type or namespace 'MagicaCloth2' could not be found` | `YamoDependencyDetector` 가 아직 동작 못 한 초기 상태. Unity 한 번 재컴파일 후 해결 |
| `YAMO_HAS_*` 심볼이 안 생김 | 1) 외부 어셈블리 이름 정확한지 확인 (`MagicaClothV2`, `VRM`) 2) `Detectors` 배열 오타 3) Player Settings → Scripting Define Symbols 직접 확인 |
| `AvatarPhysicsMigrator` / Hub 등 메뉴가 안 보임 | 두 패키지 (MagicaCloth, VRM) 중 하나라도 없으면 Physics/Biped asmdef 가 비활성. **정상 동작**. |
| 베이크 결과물에 BlendShape 가 죽음 (예: 눈감기 100 적용 후 베이크하면 EyesClose 가 0 으로 굽혀짐) | `Zero BlendShapes Before Bake` 옵션이 OFF 임. 기본 ON 상태로 사용 |
| 본 이름의 점 (`.`) 이 `_` 로 바뀜 | 이전 버전 잔재. 현재는 `UseMayaCompatibleNames = false` 로 export 옵션 명시되어 점 보존됨 |
| 머티리얼 매핑 오류로 베이크가 중단됨 | 원본 Material을 자산으로 저장했는지, 렌더러/슬롯이 일치하는지 확인. 0.10.0부터 자동 매핑하며 모호한 연결은 중단 |
| Secondary 의 VRMSpringBone 이 1 개로 줄어듦 | 해결됨. `MigrateVRMSpringBone` 가 `AddComponent` 로 항상 새로 추가, `clearedDsts` 로 재실행 누적만 방지 |
| Spine→Neck 본이 5 개인데 휴머노이드 리네임이 안 됨 | 의도된 abort. 본 계층 정리 후 재시도. 정상 chain intermediates ≤ 2 |
| Hub 단축키 충돌 | `Edit ▸ Shortcuts` → "YAMO/Open Tool Hub" 검색 → 다른 키로 변경 |

## 9. 변경 이력 요약

### 0.10.2
- Asset Checker 검사도구 5번 FBX Material Slot Check 추가: 슬롯 수 불일치 및 빈 서브메시/누락·반복 재질 검사, 문제 위치와 해결 방법 안내.
- Avatar Bake에서 동일 검사를 실행하여 슬롯 수 불일치가 있으면 스냅샷 생성·원본 상태 변경·FBX 출력 전에 중단.
- FBX 매핑 오류에 원본 Materials/SubMeshes 수와 FBX Materials 수, 검사 도구 위치 표시.
- 검사기는 읽기 전용이며 원본 머티리얼이나 메시를 자동 수정하지 않는다.
- 검증: Main Unity 컴파일 오류·경고 0개, EditMode 회귀 테스트 8개 통과, 실제 아바타 사전 차단 및 씬/출력 무변경 확인.

### 0.10.0
- Avatar Bake & Prefab를 1~4번 하위 탭으로 구성하고, 4번 Scale Bake 추가.
- 루트 배율을 메시/본에 베이크해 원본 프리팹 옆에 배율 이름으로 저장. 원본과 배율별 숨김 명세 보존.
- Read/Write와 Legacy Blend Shape Normals 자동 활성화, 원본 머티리얼 자동 매핑.
- Bip001 전용 `_Avatar.fbx`에서 Humanoid Avatar 생성 후 본체 FBX와 프리팹에 연결.
- 원본 NiloToon 컨트롤러의 설정·활성화 상태·내부 참조를 생성 프리팹에 이관.

### 0.9.0
- Asset Checker `10. Boneless SMR Fixer` 추가 — bones/bindposes 가 0개인 SkinnedMeshRenderer(FBX/VRM 익스포트 시 메시 소실)를 검출하고, 같은 부모·같은 로컬 트랜스폼에 `<이름>_Bone` 을 만들어 100% 스키닝.
- Asset Checker `9. Magica Collider Symmetry Fixer` 추가 — Biped 아바타의 MagicaCloth2 콜라이더 Symmetry Target 을 반대편 Primary 본으로 지정.
- Material And Texture Tool 섹션 4 를 `Convert NiloToon` 으로 교체(기존 "닐로툰 매트캡 자동 인식기" 제거) — 머티리얼 백업(폴더 안 TSV, 폴더 선택식 복구) → lilToon 메인 컬러/HSV·Gamma/그라디언트 텍스처 굽기 → NiloToon Auto setup → 텍스처 없는 활성 기능 정리. NiloToon 0.17.14 이상에서만 노출, 이미 NiloToon 인 아바타는 무동작.
- 머티리얼 복사가 현재 셰이더에 없는 프로퍼티의 잔여 텍스처 참조도 복사·재지정(`CopyStaleTextureReferences`), `CollectDuplicates` 의 비텍스처 프로퍼티 에러 로그 제거.

### 0.8.0
- Added BlendShape Curve Remapper with Mesh-path/property selection, configurable value mapping, Linear tangents, and EditMode coverage.
- Updated the Miltina Biped template FBX and its Humanoid avatar mapping/import settings.

### 0.5.7
- BlendShapeLookAt: `headForwardLocal` 기본값 `(0,1,0)`, `headUpLocal` 기본값 `(-1,0,0)` 으로 변경

### 0.5.6
- YamoCam Follow: `positionOffset` 및 축 마스킹(X/Y/Z)을 타겟 로컬 공간 기준으로 변경 → 타겟 루트 회전 시에도 카메라 상대 위치 유지
- `MainCameraScreenshotCapture` 추가 (`Editor/Camera/`) — 에디트 모드 Main Camera PNG 즉시 저장, Scene View Overlay 버튼
- BipedConverter FBX 템플릿 파일 추가 (`Editor/BipedConverter/Templates/`)

### 0.3.0
- Runtime asmdef 도입 (`YAMO.UnityTools.Runtime`)
- BlendShapeLink, YamoCam 런타임 컴포넌트 추가
- Avatar Bake & Prefab Pipeline 추가 (신규 Biped asmdef)
  - `AvatarBakePrefabWindow`, `AvatarBakePipeline`, `AvatarBakePreUtilities`, `YamoBoneNormalizer`
  - 마이그레이션 코어 (`AvatarMigrationCore`) 를 `AvatarPhysicsMigrator` 에서 추출, Bake Pipeline 도 같은 코어 호출
- Master Hub (`YamoToolHub`) 추가 — 4 탭 통합 + 단축키
- Anim Clip Reducer (구 머슬 클립 압축기) 통합 — `Editor/Animation/AnimBaker/`
- 통합 도구로 인한 기존 도구 흡수:
  - `ObjectNameModifier` + `MissingScriptRemover` + `FindMissingBones` + `FindUnusedBones` → `YamoAssetChecker` (5 섹션)
  - `NilotoonMaterialMatcapSetter` → `MaterialAndTextureCollectorWindow` (4 섹션)
- 폴더 정리: `Hierarchy/`, `Layout/`, `Materials/` 폴더 제거 (도구 흡수 + 미사용 도구 제거)
- 네임스페이스 통일: `Streamingle.AnimationTools`, `YAMO.BlendShapeLink` → `YAMO.UnityTools[.Editor]`

### 0.2.0
- Stream Deck 통합 제거
- 외부 패키지 자동 감지 도입 (`YamoDependencyDetector`)
- Physics asmdef 분리 (`YAMO.UnityTools.Physics.Editor`)

---

**이 문서 업데이트 원칙**: 스크립트 추가·제거·이름 변경하면 §2(폴더 구조)와 §5(상세 해설)에 즉시 반영. asmdef 변경은 §3, 의존성 변경은 §4, 컨벤션은 §6, 변경이 누적되면 §9 에 한 줄 추가.

## Avatar Snapshot (Unity 6/7)

1. Play Mode에서 아바타를 원하는 프레임에 두고, 필요하면 Unity를 일시정지한다.
2. Hierarchy에서 아바타 루트를 선택하고 `Tools > YAMO > Animation > Avatar Snapshot`을 연다. Tool Hub의 Animation 탭에서도 열 수 있다.
3. 저장 폴더를 지정하거나 씬 파일 옆 `Snapshot` 폴더를 기본값으로 사용한 뒤 저장한다. 같은 이름의 기존 프리팹은 덮어쓰지 않는다.
4. Play Mode를 종료하고 Project 창에서 프리팹을 씬으로 드래그한다. Transform과 Skinned Mesh Renderer의 BlendShapes를 직접 조정할 수 있다.

씬에 있던 프리팹은 플레이 진입 전에 원본 경로를 기록해 Variant로 저장한다. 런타임에 생성되어 Unity가 원본 연결을 제공하지 않는 오브젝트는 일반 프리팹으로 저장된다. 사본은 Animator, Animation, Timeline, 제약, MonoBehaviour와 Cloth의 구동을 끄고 Rigidbody를 Kinematic으로 바꾼 상태로 저장한다. 아바타 내부와 프로젝트 에셋 참조를 보존하며, 씬 밖으로 함께 가져갈 수 없는 참조는 비우고 건수를 표시한다. 본과 표정 가중치를 저장하는 기능으로, GPU 변형이나 Cloth의 정점별 시뮬레이션 결과는 베이크하지 않는다.


## 0.10.4: 현재 선택 대상

Hub 및 단독 도구의 작업 대상은 실행 시점의 Hierarchy/Project 선택을 따릅니다. 입력 드래그 대신 현재 대상 이름을 읽기 전용으로 표시합니다. 선택 해제 또는 타입 불일치 시 이전 대상에 실행하지 않습니다. 검사 결과는 선택 변경 시 무효화하며 Bake 출력 경로도 새 대상으로 재설정합니다. 출력 폴더/템플릿/참조 클립 등 보조 입력은 유지합니다. Facial Optimizer는 선택한 AnimationClip들, Clip Reducer/Remapper는 선택한 AnimationClip을 사용합니다.

## 0.10.5: Shared facial conversion and Game View capture

FacialCsvToAnimation.cs / FacialCsvToAnimationWindow.cs and FacialFbxToAnimation.cs now live in Editor/Animation. The old Assets/Scripts/Editor copies must be removed when migrating to avoid duplicate classes and menu registrations. Both menus support Unity 2021.3; the CSV main toolbar button is gated to Unity 6.3+. See FacialConversion_README.md for input and output rules.

Editor/Assets/InstantiateSelectedPrefab.cs adds the selected prefab to the active scene with Undo. MainCameraScreenshotCapture reads the final displayed Game View render target. MMRP namespace and MotionBuilder mapping remain shared across projects. Avatar Snapshot updates are excluded.

## Materials & Textures · 스텐실 (0.10.10)

숫자 6 → Materials & Textures에서 사용한다. **머테리얼 및 텍스처 복사**는 복사 직전의 슬롯·서브메시·NiloToon Redrawer 연결, 셰이더와 스텐실·블렌드 설정, 원본/사본 에셋 경로와 GUID를 머티리얼 저장 폴더의 `YAMO_StencilBackup_*.md`에 남긴다. 복사할 때마다 별도 파일을 만든다.

Unity 6 이상에서 씬 아바타 루트를 선택하고 **Deferred 스텐실 호환 적용**을 누른다. 현재 아바타와 URP Deferred 렌더러에서 설정을 읽으며 백업 문서는 필요하지 않다. 공식 NiloToon URP가 설치된 프로젝트에서 사용한다. 보강 구현이 없는 프로젝트에서는 패키지의 YAMO 보강 파일을 `Assets/NiloToonURP/YAMO_Custom`에 설치하고 컴파일 후 적용한다. 원본 복원은 결과 창에서 실행한다.
