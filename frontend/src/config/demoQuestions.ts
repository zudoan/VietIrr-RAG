/**
 * BỘ CÂU HỎI THỬ NGHIỆM THỰC TẾ TRÊN GIAO DIỆN WEB (VERIFIED DEMO QUESTIONS)
 * Toàn bộ các câu hỏi đã được kiểm định nguồn gốc tài liệu PDF công khai (Corpus V5 + R6)
 * và xác minh trực tiếp qua API public:
 * Corpus V5 Structured / R6 Hybrid Retrieval -> Qwen2.5:7B -> Citation Guard -> PDF Provenance.
 *
 * Kiểm toán và đối chiếu live: 16/12/2026
 */

export type DemoVerificationStatus = 'E2E_VERIFIED' | 'EXPECTED_ABSTENTION' | 'SOURCE_VERIFIED'

export interface DemoQuestionItem {
  id: string
  group: 'Số liệu đơn lẻ' | 'So sánh & Bảng' | 'Khí tượng & Hồ chứa' | 'Giới hạn hệ thống'
  category: string
  title: string
  query: string
  expectedAnswer: string
  documentId?: string
  documentTitle?: string
  pageNumber?: number
  type: 'FACTUAL_SUCCESS' | 'SAFETY_ABSTAIN'
  verificationStatus: DemoVerificationStatus
  badge: string
}

export const VERIFIED_DEMO_QUESTIONS: DemoQuestionItem[] = [
  {
    id: 'DEMO_01',
    group: 'Số liệu đơn lẻ',
    category: 'Hồ Hòa Bình (QĐ 740)',
    title: 'Mực nước dâng bình thường hồ Hòa Bình',
    query: 'Mực nước dâng bình thường của hồ Hòa Bình là bao nhiêu?',
    expectedAnswer: 'Mực nước dâng bình thường tại Hồ Hòa Bình là 117,00 m (Điều 5, QĐ 740/QĐ-TTg, trang 4).',
    documentId: 'IRR_CP_2019_ee0bca33',
    documentTitle: 'Quyết định 740/QĐ-TTg Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng',
    pageNumber: 4,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Xác minh PDF (Trang 4)',
  },
  {
    id: 'DEMO_02',
    group: 'Số liệu đơn lẻ',
    category: 'Hồ Hòa Bình (QĐ 740)',
    title: 'Dung tích toàn bộ hồ Hòa Bình',
    query: 'Dung tích toàn bộ của hồ Hòa Bình là bao nhiêu?',
    expectedAnswer: 'Dung tích toàn bộ tại Hồ Hòa Bình là 9.862,00 triệu m³ (Điều 5, QĐ 740/QĐ-TTg, trang 4).',
    documentId: 'IRR_CP_2019_ee0bca33',
    documentTitle: 'Quyết định 740/QĐ-TTg Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng',
    pageNumber: 4,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Xác minh PDF (Trang 4)',
  },
  {
    id: 'DEMO_03',
    group: 'So sánh & Bảng',
    category: 'Phụ lục I QĐ 740',
    title: 'Lưu lượng đỉnh lũ Qmax Hòa Bình (1996, 500 năm)',
    query: 'Qmax tại Hòa Bình ứng với lũ dạng năm 1996 chu kỳ 500 năm là bao nhiêu?',
    expectedAnswer: 'Lưu lượng đỉnh lũ Qmax tại Hồ Hòa Bình (lũ dạng năm 1996, chu kỳ 500 năm) là 33.671 m³/s (Phụ lục I, trang 27).',
    documentId: 'IRR_CP_2019_ee0bca33',
    documentTitle: 'Quyết định 740/QĐ-TTg Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng',
    pageNumber: 27,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Bảng 60 ô (Trang 27)',
  },
  {
    id: 'DEMO_04',
    group: 'So sánh & Bảng',
    category: 'Phụ lục I QĐ 740',
    title: 'Tổng lượng lũ W20 Sơn La (1996, 300 năm)',
    query: 'Tổng lượng lũ W20 tại Sơn La ứng với lũ dạng năm 1996 chu kỳ 300 năm là bao nhiêu?',
    expectedAnswer: 'Tổng lượng lũ W20 tại Hồ Sơn La (lũ dạng năm 1996, chu kỳ 300 năm) là 19,74 tỷ m³ (Phụ lục I, trang 27).',
    documentId: 'IRR_CP_2019_ee0bca33',
    documentTitle: 'Quyết định 740/QĐ-TTg Quy trình vận hành liên hồ chứa trên lưu vực sông Hồng',
    pageNumber: 27,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Bảng 60 ô (Trang 27)',
  },
  {
    id: 'DEMO_05',
    group: 'Khí tượng & Hồ chứa',
    category: 'Lưu vực sông Hoàng Long',
    title: 'Lượng mưa trạm Ninh Bình',
    query: 'Theo Bản tin dự báo nguồn nước Lưu vực sông Hoàng Long (Từ 01/6 đến 30/6/2019), lượng mưa trong tháng 5, từ 1/5 đến 28/5/2019 của NINH BÌNH được ghi nhận là bao nhiêu?',
    expectedAnswer: 'Lượng mưa tại Ninh Bình trong tháng 5 từ 1/5 đến 28/5/2019 là 239 mm (đạt 139% TBNN).',
    documentId: 'IRR_CTL_2019_1fc21515',
    documentTitle: 'Bản tin dự báo nguồn nước Lưu vực sông Hoàng Long (Từ 01/6 đến 30/6/2019)',
    pageNumber: 1,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Xác minh PDF (Trang 1)',
  },
  {
    id: 'DEMO_06',
    group: 'Khí tượng & Hồ chứa',
    category: 'Lưu vực sông Thương',
    title: 'Dự báo lượng mưa trạm Hữu Lũng',
    query: 'Theo Bản tin dự báo nguồn nước Lưu vực sông Thương (kỳ từ 19/7 đến 25/7/2019), dự báo lượng mưa tuần tới tại trạm Hữu Lũng là bao nhiêu mm?',
    expectedAnswer: 'Dự báo lượng mưa tuần tới tại trạm Hữu Lũng là 119 mm (Bảng 1, trang 1).',
    documentId: 'IRR_CTL_2019_a1445f42',
    documentTitle: 'Bản tin dự báo nguồn nước Lưu vực sông Thương (Từ 19/7 đến 25/7/2019)',
    pageNumber: 1,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Xác minh PDF (Trang 1)',
  },
  {
    id: 'DEMO_07',
    group: 'Khí tượng & Hồ chứa',
    category: 'Lưu vực sông Mã (QĐ 214)',
    title: 'Mực nước dâng bình thường hồ Hồi Xuân',
    query: 'Mực nước dâng bình thường của hồ Hồi Xuân là bao nhiêu?',
    expectedAnswer: 'Mực nước dâng bình thường tại Hồ Hồi Xuân là 80,00 m (Điều 4, QĐ 214/QĐ-TTg, thông số xuyên trang 5→6).',
    documentId: 'IRR_CP_2018_b4331af5',
    documentTitle: 'Quyết định 214/QĐ-TTg Quy trình vận hành liên hồ chứa trên lưu vực sông Mã',
    pageNumber: 6,
    type: 'FACTUAL_SUCCESS',
    verificationStatus: 'E2E_VERIFIED',
    badge: 'Xuyên trang PDF (Trang 6)',
  },
  {
    id: 'DEMO_08',
    group: 'Giới hạn hệ thống',
    category: 'Thực thể mơ hồ',
    title: 'Hồ Bá Thước (Cần làm rõ 1 hay 2)',
    query: 'Mực nước chết của hồ Bá Thước là bao nhiêu?',
    expectedAnswer: 'Hệ thống phát hiện có nhiều công trình phù hợp (Hồ Bá Thước 1, Hồ Bá Thước 2) và hỏi lại người dùng thay vì đoán nhầm.',
    type: 'SAFETY_ABSTAIN',
    verificationStatus: 'EXPECTED_ABSTENTION',
    badge: 'Hỏi làm rõ (Ambiguous)',
  },
  {
    id: 'DEMO_09',
    group: 'Giới hạn hệ thống',
    category: 'Không có bằng chứng PDF',
    title: 'Hồ Trị An (Trả lời tham khảo + Cảnh báo)',
    query: 'Hồ Trị An có vai trò gì đối với thủy lợi và cấp nước vùng Đông Nam Bộ?',
    expectedAnswer: 'Kho PDF không có tài liệu về Hồ Trị An: hệ thống vẫn cho AI trả lời tham khảo bằng kiến thức chung và gắn lưu ý rõ ràng rằng nội dung chưa có bằng chứng PDF.',
    type: 'SAFETY_ABSTAIN',
    verificationStatus: 'EXPECTED_ABSTENTION',
    badge: 'Tham khảo AI (Không bằng chứng PDF)',
  },
]
