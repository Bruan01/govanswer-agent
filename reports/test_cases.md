# 测试案例（金标）

- 案例：30 个（覆盖 12 个事项）；对比对：14 个
- 金标定义：在给出的完整事实下，依据指南原文整理的『确定需要』材料集合；不含『待确认』材料。

## 1. 案例

| 案例 | 事项 | 说明 | 输入事实 | 金标确定材料 |
| --- | --- | --- | --- | --- |
| FS-001-A | FS-001 失业保险金申领 | 事实齐全，本人办理，单位参保 | involuntary_job_loss=true；insurance_months=18；unemployment_registered=true；seeking_work=true；has_termination_document=true；card_usable=true；insurance_type="employee"；application_actor="self"；is_veteran=false；high_risk_situation=false | 失业保险待遇申请表、社会保障卡或身份证、解除或终止劳动关系证明材料、失业登记 |
| FS-001-B | FS-001 失业保险金申领 | 同上，改为委托他人代办 | involuntary_job_loss=true；insurance_months=18；unemployment_registered=true；seeking_work=true；has_termination_document=true；card_usable=true；insurance_type="employee"；application_actor="delegate"；is_veteran=false；high_risk_situation=false | 失业保险待遇申请表、社会保障卡或身份证、解除或终止劳动关系证明材料、个人委托书、失业登记、代办人身份证明、被委托人承诺书 |
| FS-001-C | FS-001 失业保险金申领 | 同上，改为灵活就业身份参保 | involuntary_job_loss=true；insurance_months=18；unemployment_registered=true；seeking_work=true；has_termination_document=true；card_usable=true；insurance_type="flexible"；application_actor="self"；is_veteran=false；high_risk_situation=false | 失业保险待遇申请表、社会保障卡或身份证、灵活就业人员失业保险待遇申请表、解除或终止劳动关系证明材料、失业登记 |
| FS-001-D | FS-001 失业保险金申领 | 事实齐全，但无法提供解除/终止证明 | involuntary_job_loss=true；insurance_months=18；unemployment_registered=true；seeking_work=true；has_termination_document=false；card_usable=true；insurance_type="employee"；application_actor="self"；is_veteran=false；high_risk_situation=false | 失业保险待遇申请表、社会保障卡或身份证、广东省社会保险证明事项告知承诺书（失业保险申领）、失业登记 |
| FS-001-E | FS-001 失业保险金申领 | 事实齐全，但社保卡不可正常使用 | involuntary_job_loss=true；insurance_months=18；unemployment_registered=true；seeking_work=true；has_termination_document=true；card_usable=false；insurance_type="employee"；application_actor="self"；is_veteran=false；high_risk_situation=false | 失业保险待遇申请表、社会保障卡或身份证、解除或终止劳动关系证明材料、申请人银行存折、借记卡、劳动关系证明资料、失业登记 |
| FS-002-H | FS-002 《出生医学证明》签发 | 机构内出生（广东、有资质），母亲本人申领，父母信息齐全 | birth_setting="facility"；birth_in_guangdong=true；qualified_birth_facility=true；planned_registration_in_guangdong=true；missing_parent_info="none"；mother_info_verifiable=true；birth_application_actor="mother" | 出生医学证明首次签发申请表、居民身份证 |
| FS-002-I | FS-002 《出生医学证明》签发 | 机构外出生且拟在广东落户 | birth_setting="outside"；birth_in_guangdong=true；qualified_birth_facility=true；planned_registration_in_guangdong=true；missing_parent_info="none"；mother_info_verifiable=true；birth_application_actor="mother" | 出生医学证明首次签发申请表、居民身份证、亲子鉴定证明、亲子关系声明 |
| FS-002-H2 | FS-002 《出生医学证明》签发 | 机构内出生，由父亲申领，母亲信息可核实 | birth_setting="facility"；birth_in_guangdong=true；qualified_birth_facility=true；planned_registration_in_guangdong=true；missing_parent_info="none"；mother_info_verifiable=true；birth_application_actor="father" | 出生医学证明首次签发申请表、居民身份证、办理出生医学证明授权委托书 |
| FS-002-J | FS-002 《出生医学证明》签发 | 机构内出生，由父亲申领，母亲信息无法核实 | birth_setting="facility"；birth_in_guangdong=true；qualified_birth_facility=true；planned_registration_in_guangdong=true；missing_parent_info="none"；mother_info_verifiable=false；birth_application_actor="father" | 出生医学证明首次签发申请表、居民身份证、亲子鉴定证明、办理出生医学证明授权委托书 |
| FS-003-AB | FS-003 社会保障卡补领、换领、换发 | 在广东省内 | in_guangdong=true | 广东省社会保障卡个人业务申请表、有效身份证件（原件） |
| FS-004-L | FS-004 申领居民身份证 | 佛山户籍，15 周岁 | applicant_scope="foshan_hukou"；age=15；within_3_months_of_16=true | 居民身份证数字相片采集检测回执、未满16周岁由监护人携同前往申领的，提供监护人…、居民户口簿 |
| FS-004-M | FS-004 申领居民身份证 | 佛山户籍，20 周岁，在满16周岁后三个月内申领 | applicant_scope="foshan_hukou"；age=20；within_3_months_of_16=true | 居民身份证数字相片采集检测回执、居民户口簿 |
| FS-005-AC | FS-005 补领居民身份证 | 身份证丢失，20 周岁 | id_lost_or_damaged=true；age=20 | 居民身份证数字相片采集检测回执 |
| FS-005-AD | FS-005 补领居民身份证 | 身份证丢失，15 周岁 | id_lost_or_damaged=true；age=15 | 居民身份证数字相片采集检测回执、未满16周岁由监护人携同前往申请补领的，提供监… |
| FS-006-N | FS-006 港澳台居民居住证补（换）领 | 居住证丢失，持有效出入境证件 | residence_card_reason="lost"；has_travel_document=true | 港澳台居民来往内地通行证、近期港澳台居民居住证数字相片采集回执 |
| FS-006-O | FS-006 港澳台居民居住证补（换）领 | 居住地变更换领 | residence_card_reason="address_changed"；has_travel_document=true | 港澳台居民来往内地通行证、近期港澳台居民居住证数字相片采集回执、港澳居民居住证、对于地址变更换领的，提供地址变更的证明材料 |
| FS-007-AE | FS-007 《出生医学证明》补发 | 出生医学证明遗失 | lost_birth_certificate=true | 出生医学证明补发申请表、居民身份证、原签发出生医学证明所依据的出生医学证明首次签发…、出生医学证明补发书面申请 |
| FS-008-P | FS-008 内地居民补领婚姻登记证 | 补领结婚证，条件齐全 | in_marriage_registry_scope=true；registered_and_maintained=true；has_valid_id=true；has_marriage_record=true；in_person=true；cert_type="marriage" | 申请补领婚姻登记证声明书、居民身份证、婚姻登记记录证明/加盖印章的婚姻登记档案、双人合影照片（补领结婚证） |
| FS-008-Q | FS-008 内地居民补领婚姻登记证 | 补领离婚证，条件齐全 | in_marriage_registry_scope=true；registered_and_maintained=true；has_valid_id=true；has_marriage_record=true；in_person=true；cert_type="divorce" | 申请补领婚姻登记证声明书、居民身份证、婚姻登记记录证明/加盖印章的婚姻登记档案、单人证件照片（补领离婚证） |
| FS-009-R | FS-009 生育津贴支付 | 2026-01-01 后分娩，本人办理，参保满12个月 | maternity_benefit_eligible=true；event_date_period="from_2026"；application_actor="self"；insured_under_12_months=false；employer_account_issue=false；former_employer_deregistered=false | 有效身份证件或医保电子凭证或社会保障卡、《佛山市生育保险信息采集表》、病历资料（门诊）/出院记录（住院） |
| FS-009-S | FS-009 生育津贴支付 | 2026-01-01 前分娩，委托代办，连续参保不满12个月 | maternity_benefit_eligible=true；event_date_period="before_2026"；application_actor="delegate"；insured_under_12_months=true；employer_account_issue=false；former_employer_deregistered=false | 信息采集表、有效身份证件或医保电子凭证或社会保障卡、病历资料（门诊）/出院记录（住院）、《授权委托书》/《佛山市生育津贴申领知情同意书… |
| FS-009-S2 | FS-009 生育津贴支付 | 2026-01-01 前分娩，本人办理，参保满12个月 | maternity_benefit_eligible=true；event_date_period="before_2026"；application_actor="self"；insured_under_12_months=false；employer_account_issue=false；former_employer_deregistered=false | 信息采集表、有效身份证件或医保电子凭证或社会保障卡、病历资料（门诊）/出院记录（住院） |
| FS-010-T | FS-010 灵活就业社保补贴申领 | 就业困难人员，本市办理登记/认定 | employment_difficulty=true；graduate_within_2_years=false；flexible_employment_registered=true；self_paid_insurance=true；hardship_registered_location="in_city" | 灵活就业社保补贴申请表、符合条件人员基本身份类证明（身份证、港澳居民居… |
| FS-010-T3 | FS-010 灵活就业社保补贴申领 | 就业困难人员，同时也是毕业2年内高校毕业生 | employment_difficulty=true；graduate_within_2_years=true；flexible_employment_registered=true；self_paid_insurance=true；hardship_registered_location="in_city" | 灵活就业社保补贴申请表、符合条件人员基本身份类证明（身份证、港澳居民居…、毕业证书（以毕业2年内高校毕业生身份申请时提供… |
| FS-010-V | FS-010 灵活就业社保补贴申领 | 就业困难人员，在广东省内其他市办理登记/认定 | employment_difficulty=true；graduate_within_2_years=false；flexible_employment_registered=true；self_paid_insurance=true；hardship_registered_location="other_city" | 灵活就业社保补贴申请表、符合条件人员基本身份类证明（身份证、港澳居民居…、属就业困难人员的：就业困难人员须在本省办理登记… |
| FS-011-W | FS-011 就业登记 | 在广东灵活就业，需打印《就业创业证》 | in_guangdong=true；self_employed_or_flexible=true；no_employer_relationship=true；need_employment_certificate_book=true；need_print_record=false | 个人就业登记申请表、2寸彩照一张（打印《就业创业证》需提供）、本人基本身份类证明（居民身份证（户口簿）、香港… |
| FS-011-W2 | FS-011 就业登记 | 同上，但不需要打印《就业创业证》 | in_guangdong=true；self_employed_or_flexible=true；no_employer_relationship=true；need_employment_certificate_book=false；need_print_record=false | 个人就业登记申请表、本人基本身份类证明（居民身份证（户口簿）、香港… |
| FS-011-W3 | FS-011 就业登记 | 不需要打印证书，但需要打印信息记录 | in_guangdong=true；self_employed_or_flexible=true；no_employer_relationship=true；need_employment_certificate_book=false；need_print_record=true | 个人就业登记申请表、本人基本身份类证明（居民身份证（户口簿）、香港…、就业创业证（打印信息记录需提供） |
| FS-012-Y | FS-012 市外迁入-稳定居住就业 | 在佛山有自有产权住宅（稳定就业满3年但无稳定住所） | non_foshan_hukou=true；owns_property_in_foshan=true；stable_employment_3y=true；has_stable_residence=false；gaoming_residence_half_year=false | 入户申请审批表、申请人、随迁人的居民身份证（年满16周岁或以上…、入户地址房产证件、单位同意入户证明及集体户口簿… |
| FS-012-Y3 | FS-012 市外迁入-稳定居住就业 | 有自有产权住宅，同时满足稳定就业且有稳定住所 | non_foshan_hukou=true；owns_property_in_foshan=true；stable_employment_3y=true；has_stable_residence=true；gaoming_residence_half_year=false | 入户申请审批表、申请人、随迁人的居民身份证（年满16周岁或以上…、最近连续3年以上且申请时正在参保的佛山市社会保…、入户地址房产证件、单位同意入户证明及集体户口簿… |

## 2. 对比对

| 对 | 事项 | 修改前 | 修改后 | 改动事实 | 说明 | 金标增加 | 金标减少 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P-01 | FS-001 | FS-001-A | FS-001-B | application_actor | 本人办理 → 委托他人代办 | 个人委托书、代办人身份证明、被委托人承诺书 | — |
| P-02 | FS-001 | FS-001-A | FS-001-D | has_termination_document | 能提供解除证明 → 无法提供 | 广东省社会保险证明事项告知承诺书（失业… | 解除或终止劳动关系证明材料 |
| P-03 | FS-001 | FS-001-A | FS-001-E | card_usable | 社保卡可用 → 不可用 | 申请人银行存折、借记卡、劳动关系证明资料 | — |
| P-04 | FS-001 | FS-001-A | FS-001-C | insurance_type | 单位职工 → 灵活就业 | 灵活就业人员失业保险待遇申请表 | — |
| P-05 | FS-002 | FS-002-H | FS-002-I | birth_setting | 机构内出生 → 机构外出生 | 亲子鉴定证明、亲子关系声明 | — |
| P-06 | FS-002 | FS-002-H2 | FS-002-J | mother_info_verifiable | 母亲信息可核实 → 无法核实 | 亲子鉴定证明 | — |
| P-07 | FS-004 | FS-004-L | FS-004-M | age | 15 周岁 → 20 周岁 | — | 未满16周岁由监护人携同前往申领的，提… |
| P-08 | FS-006 | FS-006-N | FS-006-O | residence_card_reason | 证件丢失 → 居住地变更 | 港澳居民居住证、对于地址变更换领的，提供地址变更的证明… | — |
| P-09 | FS-008 | FS-008-P | FS-008-Q | cert_type | 补领结婚证 → 补领离婚证 | 单人证件照片（补领离婚证） | 双人合影照片（补领结婚证） |
| P-10 | FS-009 | FS-009-R | FS-009-S2 | event_date_period | 2026-01-01 后 → 之前 | 信息采集表 | 《佛山市生育保险信息采集表》 |
| P-11 | FS-010 | FS-010-T | FS-010-T3 | graduate_within_2_years | 非高校毕业生 → 毕业2年内高校毕业生 | 毕业证书（以毕业2年内高校毕业生身份申… | — |
| P-12 | FS-011 | FS-011-W | FS-011-W2 | need_employment_certificate_book | 需打印证书 → 不需 | — | 2寸彩照一张（打印《就业创业证》需提供） |
| P-13 | FS-012 | FS-012-Y | FS-012-Y3 | has_stable_residence | 无稳定住所 → 有稳定住所 | 最近连续3年以上且申请时正在参保的佛山… | — |
| P-14 | FS-005 | FS-005-AC | FS-005-AD | age | 20 周岁 → 15 周岁 | 未满16周岁由监护人携同前往申请补领的… | — |
