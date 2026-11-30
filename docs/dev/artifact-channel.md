# Publish artifact bất biến vào kênh thử

[← Tài liệu developer](README.md) · [Build artifact có provenance](artifact-build.md) · [Profile và quyết định owner](profile-compatibility.md) · [Sổ quyết định](../../.agents/memory/decisions.md)

`codology.artifact_channel` nhận các artifact đã được [build và kiểm](artifact-build.md) rồi đưa vào một **kênh thử nghiệm nằm trong workspace**. Đây là bề mặt publish/pull cục bộ, không phải package index công khai, không ký artifact, không cấp identity và không thay quyết định license hay signing của owner.

## Biên kênh

`ChannelPolicy(workspace, channel, publishers)` khai đường dẫn tương đối `channel` bên dưới `workspace` và ánh xạ tên publisher tới credential do caller giữ. Mọi thao tác phân giải đường dẫn bằng `resolve()` và từ chối đường dẫn tuyệt đối, `..`, đường dẫn trùng workspace hoặc đi ra ngoài workspace. Credential chỉ dùng để so sánh hằng số thời gian và **không** xuất hiện trong index, receipt hay evidence.

Kênh gồm:

- `channel.sqlite3`: index của kind/name/version, revision, digest, closure digest, provenance và trạng thái `active`/`retired`, cộng nhật ký sự kiện chỉ ghi thêm.
- `blobs/<digest>/<tên file>`: bytes artifact theo địa chỉ nội dung; không ghi đè nếu digest đã tồn tại.

SQLite khóa ghi bằng `BEGIN IMMEDIATE`, nên hai publisher cùng tranh một version được xếp hàng: bản đầu tiên thắng, bản sau nhận `ImmutableVersion`. Đây là hàng đợi của index, không phải cam kết build bit-for-bit.

## Tin cậy tách khỏi payload

`TrustedArtifact` mang `ArtifactRef`, revision, digest bytes và **toàn bộ** dependency closure lấy từ nguồn tin cậy riêng (ví dụ evidence build đã kiểm ở ngoài artifact). `TrustPolicy` chỉ tra cứu theo cặp chính xác `(name, version, kind)`.

`publish()` và `pull()` đều bắt buộc:

1. provenance ngoài payload khớp kind/name/version/revision/digest/closure với trust policy;
2. `verify_artifact()` tính lại digest bytes và danh sách file, đối chiếu digest đáng tin truyền từ nguồn riêng;
3. index và blob được pull phải cùng khớp digest, closure digest và revision đã tin.

Digest đi kèm payload hoặc nằm trong index **không** đủ để chứng thực: nếu chỉ sửa payload, sửa blob đã publish hoặc sửa provenance trong index, thao tác bị từ chối. Artifact thiếu closure, closure sai hoặc version không khớp cũng bị chặn trước khi trả file.

## Không có `latest`

Mọi API lấy artifact đều nhận `ArtifactRef` với version cụ thể. `latest`, `newest`, `head`, `current`, `any`, `*` và version không hợp lệ bị từ chối bằng `LatestRefused` hoặc `ChannelError`, kể cả khi caller tự tạo ref không đi qua constructor. `list_versions()` chỉ liệt kê các version `active` để khám phá; nó không resolve hay chọn bản cho execution.

| Thao tác | Kết quả |
| --- | --- |
| `publish()` lần đầu | ghi blob và index, trả receipt `published` |
| `publish()` lại cùng version, cùng bytes/closure | receipt `already_published`, không ghi lại |
| `publish()` cùng version nhưng bytes/closure/revision khác | `ImmutableVersion` |
| Publisher hoặc credential sai | `PublishDenied` |
| Payload, provenance, closure, digest hoặc đường dẫn kênh sai | `TrustViolation`, `ChannelBoundary` hoặc `ArtifactBuildError` |
| `pull()` không có bản được admit | `ArtifactUnavailable` |

## Retirement và retention

`retire()` chuyển một version sang `retired`: version đó biến khỏi `list_versions()` nhưng **vẫn pull được theo pin chính xác**. `retain()` ghi bảo vệ cho một version. `prune()` chỉ xóa các bản đã retired, không được retain và không nằm trong tập `pinned` do caller đưa vào; blob chỉ bị unlink khi không còn row index nào tham chiếu digest đó. Không có default, `latest` hay suy diễn pin từ execution. Vì vậy retirement/retention không làm mất artifact đang được consumer pin.

## Receipt

Mọi thay đổi trả `ChannelReceipt` với action, state, actor, channel, artifact, revision, digest, closure digest và thời gian. `to_dict()` chỉ ghi các field đó; credential, hash credential hay token không bao giờ được ghi receipt. Evidence publish/pull của kênh thử nằm ở [worker artifact](../../artifacts/sprint-10/workers/S10-T07-A1.md).

## Giới hạn

- Kênh nằm trong workspace, không network, không publish công khai, không push Git, không release.
- Không ký, không chọn license, không cấp quyền DB và không thay support matrix; các quyết định D2/D5/D6 vẫn do owner.
- Chưa cài sạch ngoài checkout, resolve pin cho execution, migration hay rollback — thuộc các bước tiếp theo.
- SQLite index đảm bảo tính nguyên tử của một thay đổi trong kênh; nó không thay thế access control hệ điều hành và không bảo vệ khỏi process chạy cùng OS user.

## Liên kết

- [Module kênh](../../src/codology/artifact_channel.py) · [Test tập trung](../../tests/test_artifact_channel.py)
- [Build và verify artifact](artifact-build.md) · [Changelog](../../CHANGELOG.md)
