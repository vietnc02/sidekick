# Thuật ngữ IT cơ bản

## API (Application Programming Interface)
API là "hợp đồng" quy định cách một phần mềm yêu cầu dịch vụ từ phần mềm khác: gửi gì, nhận lại gì. Ví von: API như thực đơn và người phục vụ ở nhà hàng — bạn không cần vào bếp, chỉ gọi món theo thực đơn và nhận món. Ứng dụng: app đặt xe gọi API bản đồ để tính đường, website gọi API thanh toán để trừ tiền. Liên quan: REST, GraphQL, SDK, endpoint.

## REST
REST là một phong cách thiết kế API dựa trên HTTP, trong đó mỗi tài nguyên (người dùng, đơn hàng...) có một địa chỉ URL và được thao tác bằng các phương thức GET (đọc), POST (tạo), PUT/PATCH (sửa), DELETE (xóa). Dữ liệu thường trao đổi bằng JSON. REST là "stateless": mỗi request tự chứa đủ thông tin, server không nhớ request trước. Liên quan: API, HTTP, GraphQL.

## HTTP và HTTPS
HTTP là giao thức trình duyệt và server dùng để trao đổi trang web và dữ liệu: client gửi request, server trả response kèm mã trạng thái (200 thành công, 404 không tìm thấy, 500 lỗi server). HTTPS là HTTP được mã hóa bằng TLS, để người ở giữa không đọc hay sửa được dữ liệu. Ví von: HTTP như gửi bưu thiếp ai cũng đọc được, HTTPS như gửi thư trong phong bì niêm phong.

## DNS (Domain Name System)
DNS là "danh bạ điện thoại" của Internet: chuyển tên miền dễ nhớ (google.com) thành địa chỉ IP mà máy tính dùng để kết nối. Khi bạn gõ một tên miền, máy hỏi DNS resolver, resolver tra qua các tầng (root, TLD, authoritative) rồi trả về IP và lưu cache một thời gian (TTL). Lỗi DNS khiến web "không vào được" dù server vẫn chạy.

## Container và Docker
Container là cách đóng gói ứng dụng cùng mọi thứ nó cần (thư viện, cấu hình) để chạy giống hệt nhau trên mọi máy. Các container dùng chung nhân hệ điều hành của máy chủ nên nhẹ và khởi động nhanh hơn máy ảo. Docker là công cụ phổ biến nhất để build và chạy container; image là bản thiết kế, container là bản đang chạy. Ví von: container như thùng hàng tiêu chuẩn — tàu nào, cảng nào cũng xếp được.

## Máy ảo (Virtual Machine)
Máy ảo là một máy tính giả lập hoàn chỉnh, có hệ điều hành riêng, chạy trên phần mềm hypervisor (VMware, Hyper-V, KVM). Khác container: máy ảo ảo hóa cả phần cứng nên cô lập mạnh hơn nhưng nặng hơn, khởi động chậm hơn. Ví von: máy ảo như xây nhiều căn nhà riêng trên một mảnh đất, container như chia phòng trong cùng một căn nhà.

## Kubernetes
Kubernetes (viết tắt k8s) là hệ thống điều phối container: tự động triển khai, nhân bản, cân bằng tải, khởi động lại container bị lỗi và mở rộng khi tải tăng trên một cụm nhiều máy. Bạn mô tả trạng thái mong muốn ("luôn có 3 bản chạy") và Kubernetes tự duy trì. Ví von: Docker là từng nhạc công, Kubernetes là nhạc trưởng. Khái niệm chính: Pod, Node, Deployment, Service.

## Cloud computing (Điện toán đám mây)
Điện toán đám mây là thuê tài nguyên máy tính (máy chủ, lưu trữ, cơ sở dữ liệu) qua Internet, trả tiền theo mức dùng thay vì tự mua phần cứng. Ba mô hình: IaaS (thuê hạ tầng, ví dụ máy ảo EC2), PaaS (thuê nền tảng để chạy code), SaaS (dùng phần mềm hoàn chỉnh như Gmail). Nhà cung cấp lớn: AWS, Azure, Google Cloud.

## Database: SQL và NoSQL
Cơ sở dữ liệu (database) là hệ thống lưu trữ và truy vấn dữ liệu có tổ chức. SQL (quan hệ) lưu dữ liệu trong bảng có cấu trúc cố định và quan hệ giữa các bảng, mạnh về tính nhất quán — ví dụ MySQL, PostgreSQL. NoSQL linh hoạt hơn về cấu trúc: dạng document (MongoDB), key-value (Redis), cột rộng (Cassandra), đồ thị (Neo4j) — hợp với dữ liệu lớn, thay đổi nhanh.

## Cache
Cache là vùng lưu tạm dữ liệu hay dùng ở nơi truy cập nhanh hơn, để lần sau khỏi phải lấy lại từ nguồn chậm. Có ở mọi tầng: cache CPU, cache trình duyệt, CDN, Redis trước database. Bài toán khó nhất là "cache invalidation": khi nào xóa dữ liệu cũ. Ví von: để chai nước trên bàn thay vì mỗi lần khát lại xuống bếp.

## Load balancer (Cân bằng tải)
Load balancer đứng trước nhiều server và chia đều request đến chúng, để không server nào quá tải và hệ thống vẫn chạy khi một server chết. Thuật toán phổ biến: round robin, ít kết nối nhất, theo IP. Ví dụ: Nginx, HAProxy, AWS ELB. Ví von: người điều phối hàng ở siêu thị chỉ khách sang quầy thu ngân đang vắng.

## Microservices
Microservices là kiến trúc chia ứng dụng thành nhiều dịch vụ nhỏ độc lập, mỗi dịch vụ lo một nghiệp vụ (đơn hàng, thanh toán, người dùng), có database riêng và giao tiếp qua API hoặc message queue. Ưu: các nhóm phát triển và triển khai độc lập, mở rộng riêng phần cần. Nhược: phức tạp về vận hành, gỡ lỗi, dữ liệu phân tán. Đối lập: kiến trúc monolith (một khối).

## CI/CD
CI (Continuous Integration — tích hợp liên tục) là tự động build và chạy test mỗi khi có code mới được đẩy lên, để phát hiện lỗi sớm. CD (Continuous Delivery/Deployment — chuyển giao/triển khai liên tục) là tự động đưa bản build đã qua test lên môi trường chạy thật. Công cụ: GitHub Actions, GitLab CI, Jenkins. Ví von: dây chuyền nhà máy có kiểm tra chất lượng tự động ở mỗi khâu.

## Git
Git là hệ thống quản lý phiên bản phân tán: lưu lại lịch sử mọi thay đổi của mã nguồn dưới dạng các commit, cho phép nhiều người làm song song trên các nhánh (branch) rồi gộp lại (merge). GitHub, GitLab là dịch vụ lưu trữ repository Git trên mạng kèm công cụ cộng tác như pull request. Ví von: Git như chức năng "lưu game" có thể quay lại bất kỳ điểm lưu nào.

## OAuth
OAuth là chuẩn ủy quyền cho phép một ứng dụng truy cập tài nguyên của bạn ở dịch vụ khác mà không cần biết mật khẩu của bạn, bằng cách dùng access token có phạm vi và thời hạn. Ví dụ "Đăng nhập bằng Google" (thực tế dùng OpenID Connect, xây trên OAuth 2.0). Ví von: đưa thẻ giữ xe cho nhân viên đỗ xe thay vì đưa cả chìa khóa nhà.

## RAG (Retrieval-Augmented Generation)
RAG là kỹ thuật cho mô hình ngôn ngữ lớn (LLM) tra cứu tài liệu liên quan trước khi trả lời, rồi dựa vào đó để trả lời — giúp giảm bịa đặt và cập nhật kiến thức mà không cần huấn luyện lại. Quy trình: cắt tài liệu thành đoạn, chuyển thành vector (embedding), lưu vào vector database; khi có câu hỏi thì tìm các đoạn gần nghĩa nhất và đưa vào prompt.

## Embedding
Embedding là cách biểu diễn văn bản (hoặc ảnh, âm thanh) thành một vector số sao cho các nội dung giống nghĩa nằm gần nhau trong không gian vector. Nhờ đó máy tìm được "Kubernetes là gì" gần với "nền tảng điều phối container" dù không trùng từ. Dùng trong tìm kiếm ngữ nghĩa, RAG, gợi ý sản phẩm.

## AI Agent
AI agent là hệ thống dùng LLM làm "bộ não" để tự lập kế hoạch và thực hiện nhiều bước nhằm đạt mục tiêu: quyết định gọi công cụ nào (tìm kiếm, chạy code, gọi API), quan sát kết quả rồi quyết định bước tiếp. Khác chatbot thông thường chỉ trả lời một lượt. Thành phần: mô hình, công cụ (tools), bộ nhớ, vòng lặp suy nghĩ - hành động.
