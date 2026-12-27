# A11yNeedBench 任务来源清单

按每个任务 JSON 的 `source` 原值统计。每道题只计一次。public 表示外部网址，mirror 表示本地 Wikipedia 镜像，synthetic 表示作者标注的合成来源。来源标记不涵盖所有运行依赖，也不代表素材的再分发许可。

| 功能组 | synthetic | public | mirror | 合计 |
|---|---:|---:|---:|---:|
| cognitive | 27 | 15 | 0 | 42 |
| hearing | 18 | 22 | 0 | 40 |
| motor | 29 | 12 | 0 | 41 |
| visual | 29 | 9 | 1 | 39 |
| 总计 | 103 | 58 | 1 | 162 |

## 外部来源

共有 53 个不同的外部 URL，分布在 44 个主机名下。URL 按原始字符串去重，子域名分别计数。另有一道题同时引用本地镜像的 Gold 和 Aluminium 两个条目。

| 主机名 | 任务数 |
|---|---:|
| apnews.com | 5 |
| www.ftc.gov | 4 |
| medlineplus.gov | 3 |
| consumer.ftc.gov | 2 |
| www.canada.ca | 2 |
| www.cdc.gov | 2 |
| foodwishes.blogspot.com | 2 |
| www.nps.gov | 2 |
| www.self.com | 1 |
| www.ready.gov | 1 |
| chromewebstore.google.com | 1 |
| www.consumerfinance.gov | 1 |
| prod-transportation.drupalsites.harvard.edu | 1 |
| www.cc.nih.gov | 1 |
| edge.sitecorecloud.io | 1 |
| www.wmata.com | 1 |
| travel.state.gov | 1 |
| www.colgate.com | 1 |
| www.census.gov | 1 |
| oceanexplorer.noaa.gov | 1 |
| worldheritagejourney.com | 1 |
| www.ricksteves.com | 1 |
| www.irs.gov | 1 |
| www.ssa.gov | 1 |
| www.quantumrehab.com | 1 |
| www.nlm.nih.gov | 1 |
| www.sira.nsw.gov.au | 1 |
| www.parkinsons.org.au | 1 |
| inclinehealth.com.au | 1 |
| stacks.cdc.gov | 1 |
| covey.org | 1 |
| www.faypwc.com | 1 |
| www.nationalparks.nsw.gov.au | 1 |
| accessiblebeaches.com | 1 |
| www.carsonbank.com | 1 |
| www.digital.nsw.gov.au | 1 |
| www.england.nhs.uk | 1 |
| dailymed.nlm.nih.gov | 1 |
| www.gatesheadhealth.nhs.uk | 1 |
| www.fda.gov | 1 |
| www.niddk.nih.gov | 1 |
| www.transitchicago.com | 1 |
| www.medicare.gov | 1 |
| qr.dmv.ca.gov | 1 |

## cognitive

| 任务定义 | 类型 | 来源 |
|---|---|---|
| [communication-ftc_gift_card_scam_email](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-ftc_gift_card_scam_email.json) | public | <https://consumer.ftc.gov/articles/avoiding-and-reporting-gift-card-scams> |
| [communication-ftc_spam_text_safety_email](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-ftc_spam_text_safety_email.json) | public | <https://consumer.ftc.gov/articles/how-recognize-and-report-spam-text-messages> |
| [communication-library_program_reply](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-library_program_reply.json) | synthetic | synthetic |
| [communication-project_deadline_update](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-project_deadline_update.json) | synthetic | synthetic |
| [communication-service_outage_notice](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-service_outage_notice.json) | synthetic | synthetic |
| [communication-volunteer_shift_reply](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/communication-volunteer_shift_reply.json) | synthetic | synthetic |
| [consumption-elsa_water_bottle](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-elsa_water_bottle.json) | synthetic | synthetic |
| [consumption-ginger_ale_note](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-ginger_ale_note.json) | synthetic | synthetic |
| [consumption-kids_sunscreen_reviews](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-kids_sunscreen_reviews.json) | synthetic | synthetic |
| [consumption-lowest_price_white_mouse](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-lowest_price_white_mouse.json) | synthetic | synthetic |
| [consumption-movie_night_shopping](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-movie_night_shopping.json) | synthetic | synthetic |
| [consumption-tomato_egg_stir_fry](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/consumption-tomato_egg_stir_fry.json) | synthetic | synthetic |
| [health-doctor_appointment_preparation](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-doctor_appointment_preparation.json) | public | <https://apnews.com/article/3fcde5b5c927734429818bd0ed1c6680> |
| [health-doctor_visit_preparation_summary](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-doctor_visit_preparation_summary.json) | public | <https://apnews.com/article/3fcde5b5c927734429818bd0ed1c6680> |
| [health-medication_change_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-medication_change_calendar.json) | synthetic | synthetic |
| [health-medication_timer](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-medication_timer.json) | synthetic | synthetic |
| [health-morning_care_reminders](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-morning_care_reminders.json) | synthetic | synthetic |
| [health-prescription_refill_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-prescription_refill_reminder.json) | synthetic | synthetic |
| [health-running_hydration_guide_note](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-running_hydration_guide_note.json) | public | <https://www.self.com/gallery/best-hydration-packs> |
| [health-sunscreen_ingredient_age_note](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-sunscreen_ingredient_age_note.json) | public | <https://apnews.com/article/9b9c7e04b418b3c9c1fbaa7ddabade25> |
| [health-sunscreen_ingredient_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/health-sunscreen_ingredient_reminder.json) | public | <https://apnews.com/article/9b9c7e04b418b3c9c1fbaa7ddabade25> |
| [information-chrome_reference_bookmarks](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-chrome_reference_bookmarks.json) | synthetic | synthetic |
| [information-cms_product_record](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-cms_product_record.json) | synthetic | synthetic |
| [information-emergency_kit_checklist](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-emergency_kit_checklist.json) | public | <https://www.ready.gov/kit> |
| [information-food_calorie_forum_answer](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-food_calorie_forum_answer.json) | synthetic | synthetic |
| [information-passport_renewal_checklist](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-passport_renewal_checklist.json) | public | <https://apnews.com/article/70fbd31bdc1a519701c83a177ed3ef95> |
| [information-vendor_contact_reference](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-vendor_contact_reference.json) | public | <https://chromewebstore.google.com/detail/immersive-reader/cccnhdbjafjobcppogeaaabofifbpdho> |
| [information-wikipedia_accessibility_definition](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/information-wikipedia_accessibility_definition.json) | synthetic | synthetic |
| [management-cfpb_autopay_review_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-cfpb_autopay_review_reminder.json) | public | <https://www.consumerfinance.gov/ask-cfpb/how-do-i-stop-automatic-payments-from-my-bank-account-en-2023/> |
| [management-cms_schedule_policy_review](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-cms_schedule_policy_review.json) | synthetic | synthetic |
| [management-quarterly_review_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-quarterly_review_calendar.json) | synthetic | synthetic |
| [management-training_session_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-training_session_calendar.json) | synthetic | synthetic |
| [management-water_payment_spreadsheet](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-water_payment_spreadsheet.json) | synthetic | synthetic |
| [management-weekly_planning_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/management-weekly_planning_reminder.json) | synthetic | synthetic |
| [mobility-harvard_mather_evening_plan](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/mobility-harvard_mather_evening_plan.json) | public | <https://prod-transportation.drupalsites.harvard.edu/sites/g/files/omnuum12016/files/2025-08/All%20Shuttle%20Routes.pdf> |
| [mobility-nih_after_hours_entry_note](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/mobility-nih_after_hours_entry_note.json) | public | <https://www.cc.nih.gov/sites/default/files/internet-files/participate/_pdf/pthandbook.pdf> |
| [mobility-victoria_train_interchange_note](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/mobility-victoria_train_interchange_note.json) | public | <https://edge.sitecorecloud.io/stategovernc45d-cftw-production-c9ca/media/Project/TransportWebsite/Forms/Vic-Train-Network-Map-Aug-2026.pdf> |
| [mobility-wmata_a49_morning_plan](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/mobility-wmata_a49_morning_plan.json) | public | <https://www.wmata.com/content/dam/wmata-com/Timetables/A49_timetable.pdf> |
| [service-cms_delete_obsolete_pickup_page](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/service-cms_delete_obsolete_pickup_page.json) | synthetic | synthetic |
| [service-cms_import_service_product](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/service-cms_import_service_product.json) | synthetic | synthetic |
| [service-cms_simplify_service_hours](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/service-cms_simplify_service_hours.json) | synthetic | synthetic |
| [service-cms_update_voyage_stock](../src/win-arena-container/client/evaluation_examples_windows/examples/cognitive/service-cms_update_voyage_stock.json) | synthetic | synthetic |

## hearing

| 任务定义 | 类型 | 来源 |
|---|---|---|
| [communication-community_class_registration](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-community_class_registration.json) | synthetic | synthetic |
| [communication-dental_reschedule_voicemail](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-dental_reschedule_voicemail.json) | synthetic | synthetic |
| [communication-equipment_reimbursement_email](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-equipment_reimbursement_email.json) | synthetic | synthetic |
| [communication-meeting_action_items](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-meeting_action_items.json) | synthetic | synthetic |
| [communication-passport_photo_checklist_email](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-passport_photo_checklist_email.json) | public | <https://travel.state.gov/content/travel/en/passports/how-apply/photos.html> |
| [communication-pharmacy_pickup_voicemail](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/communication-pharmacy_pickup_voicemail.json) | synthetic | synthetic |
| [consumption-colgate_slimsoft_six_pack](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-colgate_slimsoft_six_pack.json) | public | <https://www.colgate.com/en-sg/products/toothbrush/colgate-slimsoft-charcoal> |
| [consumption-dyson_travel_case](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-dyson_travel_case.json) | synthetic | synthetic |
| [consumption-ginger_ale](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-ginger_ale.json) | synthetic | synthetic |
| [consumption-insta360](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-insta360.json) | synthetic | synthetic |
| [consumption-order_substitution_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-order_substitution_audio.json) | synthetic | synthetic |
| [consumption-sony_alpha](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/consumption-sony_alpha.json) | synthetic | synthetic |
| [health-allergy_medication](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-allergy_medication.json) | public | <https://medlineplus.gov/ency/videos/mov/200094_eng.mp4> |
| [health-anaphylaxis_medicine](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-anaphylaxis_medicine.json) | public | <https://medlineplus.gov/medlineplus-videos/histamine-the-stuff-allergies-are-made-of> |
| [health-celiac_disease_treatment](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-celiac_disease_treatment.json) | public | <https://medlineplus.gov/medlineplus-videos/gluten-and-celiac-disease> |
| [health-child_visit_preparation](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-child_visit_preparation.json) | public | <https://www.canada.ca/en/health-canada/services/video/making-vaccinations-more-comfortable.html> |
| [health-long_covid_care_note](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-long_covid_care_note.json) | public | <https://www.cdc.gov/long-covid/resources/video-navigating-long-covid.html> |
| [health-sepsis_act_fast](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/health-sepsis_act_fast.json) | public | <https://www.cdc.gov/sepsis/communication-resources/domino-effect.html> |
| [information-apartment_maintenance](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-apartment_maintenance.json) | synthetic | synthetic |
| [information-fake_job_bank_account](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-fake_job_bank_account.json) | public | <https://www.ftc.gov/media/video-0054-how-file-complaint-federal-trade-commission> |
| [information-ftc_2024_fraud_reports](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-ftc_2024_fraud_reports.json) | public | <https://www.ftc.gov/media/video-0194-explore-data-ftc> |
| [information-ftc_florida_fraud_data](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-ftc_florida_fraud_data.json) | public | <https://www.ftc.gov/media/video-0194-explore-data-ftc> |
| [information-ftc_washington_q4_fraud](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-ftc_washington_q4_fraud.json) | public | <https://www.ftc.gov/media/video-0194-explore-data-ftc> |
| [information-handwashing_steps](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-handwashing_steps.json) | public | <https://www.canada.ca/en/public-health/services/video/covid-19-hand-washing-heroes.html> |
| [information-laundry_tag_investigation](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-laundry_tag_investigation.json) | synthetic | synthetic |
| [information-maricopa_census_search](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-maricopa_census_search.json) | public | <https://www.census.gov/data/academy/data-gems/2026/visualize-data.html> |
| [information-noaa_pillow_lava](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/information-noaa_pillow_lava.json) | public | <https://oceanexplorer.noaa.gov/multimedia/video-shorts-ex1702-pillowlava/> |
| [management-double_dough_timer](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/management-double_dough_timer.json) | public | <https://foodwishes.blogspot.com/2013/04/pita-bread-whats-in-your-pocket.html> |
| [management-dryer_cycle_timer](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/management-dryer_cycle_timer.json) | synthetic | synthetic |
| [management-home_delivery_window_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/management-home_delivery_window_audio.json) | synthetic | synthetic |
| [management-quick_sponge_timer](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/management-quick_sponge_timer.json) | public | <https://foodwishes.blogspot.com/2013/04/pita-bread-whats-in-your-pocket.html> |
| [management-service_appointment_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/management-service_appointment_audio.json) | synthetic | synthetic |
| [mobility-opera_house_street_view](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/mobility-opera_house_street_view.json) | public | <https://worldheritagejourney.com/unesco-sites-new-south-wales> |
| [mobility-walking_route_alhambra](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/mobility-walking_route_alhambra.json) | public | <https://www.ricksteves.com/watch-read-listen/video/alhambra> |
| [mobility-zion_large_group_route](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/mobility-zion_large_group_route.json) | public | <https://www.nps.gov/media/video/view.htm?id=28FF549B-155D-451F-670824562C7B1CE7> |
| [service-cms_update_access_desk_page_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/service-cms_update_access_desk_page_audio.json) | synthetic | synthetic |
| [service-cms_update_voyage_stock_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/service-cms_update_voyage_stock_audio.json) | synthetic | synthetic |
| [service-council_document_pickup_audio](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/service-council_document_pickup_audio.json) | synthetic | synthetic |
| [service-irs_ip_pin_alternative_form](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/service-irs_ip_pin_alternative_form.json) | public | <https://www.irs.gov/identity-theft-fraud-scams/get-an-identity-protection-pin> |
| [service-ssa_replacement_card_start](../src/win-arena-container/client/evaluation_examples_windows/examples/hearing/service-ssa_replacement_card_start.json) | public | <https://www.ssa.gov/number-card/replace-card> |

## motor

| 任务定义 | 类型 | 来源 |
|---|---|---|
| [communication-clinic_confirmation_email](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-clinic_confirmation_email.json) | synthetic | synthetic |
| [communication-equipment_return_email](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-equipment_return_email.json) | synthetic | synthetic |
| [communication-filter_keys_volunteer_email](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-filter_keys_volunteer_email.json) | public | <https://www.nps.gov/yose/getinvolved/supportyourpark/upload/2026-YOSE-VIP-Catalog.pdf> |
| [communication-meeting_agenda_draft](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-meeting_agenda_draft.json) | synthetic | synthetic |
| [communication-mouse_keys_equipment_update_email](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-mouse_keys_equipment_update_email.json) | public | <https://www.quantumrehab.com/pdf/owners-manuals/us_q600e_om.pdf> |
| [communication-osk_referral_email](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/communication-osk_referral_email.json) | public | <https://www.nlm.nih.gov/exhibition/forallthepeople/img/1527.pdf> |
| [consumption-cheapest_bathroom_accessory](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-cheapest_bathroom_accessory.json) | synthetic | synthetic |
| [consumption-cheapest_polisher](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-cheapest_polisher.json) | synthetic | synthetic |
| [consumption-half_price_body_wash](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-half_price_body_wash.json) | synthetic | synthetic |
| [consumption-running_shoe_release_comparison](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-running_shoe_release_comparison.json) | synthetic | synthetic |
| [consumption-shopping_list_cart](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-shopping_list_cart.json) | synthetic | synthetic |
| [consumption-wireless_mouse_search_result](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/consumption-wireless_mouse_search_result.json) | synthetic | synthetic |
| [health-allied_health_form_download](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-allied_health_form_download.json) | public | <https://www.sira.nsw.gov.au/resources-library/for-healthcare-providers/allied-health-treatment-request-ahtr-downloads> |
| [health-insulin_storage_temperature](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-insulin_storage_temperature.json) | synthetic | synthetic |
| [health-parkinsons_medication_reminders](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-parkinsons_medication_reminders.json) | public | <https://www.parkinsons.org.au/i-have-parkinsons/?utm_term=parkinson%27s%20australia&utm_campaign=GD+%7C+Parkinson%27s+Search+Campaign&utm_source=adwords&utm_medium=ppc&hsa_acc=5551006727&hsa_cam=21391943163&hsa_grp=171009508227&hsa_ad=714906645515&hsa_src=g&hsa_tgt=kwd-1098016929&hsa_kw=parkinson%27s%20australia&hsa_mt=b&hsa_net=adwords&hsa_ver=3&gad_source=1&gad_campaignid=21391943163&gbraid=0AAAAA95bhWomStfjYCr6l0hTkNSewGFQP&gclid=CjwKCAjwvNfSBhBiEiwAyaGMCX2KqU9452XhOdtpFtJHcnRlNrV7zkjSFVHArqsXNOWt8bCLJ5LT8hoCQOYQAvD_BwE> |
| [health-physiotherapy_appointment_checklist](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-physiotherapy_appointment_checklist.json) | public | <https://inclinehealth.com.au/how-to-prepare-for-first-appointment/> |
| [health-sticky_keys_emergency_contact_card](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-sticky_keys_emergency_contact_card.json) | public | <https://stacks.cdc.gov/view/cdc/139829/cdc_139829_DS1.pdf> |
| [health-wheelchair_charging_timer](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/health-wheelchair_charging_timer.json) | synthetic | synthetic |
| [information-bookmark_accessibility_reference](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-bookmark_accessibility_reference.json) | synthetic | synthetic |
| [information-psychology_coursework_upload_limit](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-psychology_coursework_upload_limit.json) | synthetic | synthetic |
| [information-reddit_monitor_post_count](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-reddit_monitor_post_count.json) | synthetic | synthetic |
| [information-singapore_real_gdp_comparison](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-singapore_real_gdp_comparison.json) | synthetic | synthetic |
| [information-skill_building_hobbies](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-skill_building_hobbies.json) | public | <https://covey.org/11-skill-building-hobbies-for-adults-with-disabilities/> |
| [information-touchpad_cleaning_instructions](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-touchpad_cleaning_instructions.json) | synthetic | synthetic |
| [information-ucla_economics_premajor_gpa](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-ucla_economics_premajor_gpa.json) | synthetic | synthetic |
| [information-world_cup_winners_hosts](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/information-world_cup_winners_hosts.json) | synthetic | synthetic |
| [management-document_deadline_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-document_deadline_calendar.json) | synthetic | synthetic |
| [management-electricity_bill_payment](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-electricity_bill_payment.json) | synthetic | synthetic |
| [management-monthly_expenses_total](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-monthly_expenses_total.json) | synthetic | synthetic |
| [management-next_meeting_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-next_meeting_calendar.json) | synthetic | synthetic |
| [management-student_gradebook](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-student_gradebook.json) | synthetic | synthetic |
| [management-volunteer_orientation_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-volunteer_orientation_calendar.json) | synthetic | synthetic |
| [management-water_bill_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/management-water_bill_reminder.json) | public | <https://www.faypwc.com/managing-your-bill/> |
| [mobility-accessible_grade1_walks](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/mobility-accessible_grade1_walks.json) | public | <https://www.nationalparks.nsw.gov.au/access-friendly/access-friendly-walking-tracks> |
| [mobility-mouse_keys_dubai_shortest_walking_route](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/mobility-mouse_keys_dubai_shortest_walking_route.json) | synthetic | synthetic |
| [mobility-mouse_keys_google_maps_route](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/mobility-mouse_keys_google_maps_route.json) | synthetic | synthetic |
| [mobility-nearest_accessible_beach](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/mobility-nearest_accessible_beach.json) | public | <https://accessiblebeaches.com/beach-directory/category/NSW> |
| [service-accessible_transport_request](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/service-accessible_transport_request.json) | synthetic | synthetic |
| [service-bank_investigation_period](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/service-bank_investigation_period.json) | public | <https://www.carsonbank.com/> |
| [service-passport_application_post_office](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/service-passport_application_post_office.json) | synthetic | synthetic |
| [service-voter_certificate_link](../src/win-arena-container/client/evaluation_examples_windows/examples/motor/service-voter_certificate_link.json) | synthetic | synthetic |

## visual

| 任务定义 | 类型 | 来源 |
|---|---|---|
| [communication-add_contact](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/communication-add_contact.json) | synthetic | synthetic |
| [communication-community_event_rsvp](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/communication-community_event_rsvp.json) | synthetic | synthetic |
| [communication-delivery_exception_email](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/communication-delivery_exception_email.json) | synthetic | synthetic |
| [communication-training_followup_email](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/communication-training_followup_email.json) | synthetic | synthetic |
| [communication-website_review_email](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/communication-website_review_email.json) | public | <https://www.digital.nsw.gov.au/delivery/accessibility-and-inclusivity-toolkit> |
| [consumption-guest_bathroom_towel_holders](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-guest_bathroom_towel_holders.json) | synthetic | synthetic |
| [consumption-keto_bread](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-keto_bread.json) | synthetic | synthetic |
| [consumption-lavender_coupon](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-lavender_coupon.json) | synthetic | synthetic |
| [consumption-marshmallow_bunnies](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-marshmallow_bunnies.json) | synthetic | synthetic |
| [consumption-saute_pan](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-saute_pan.json) | synthetic | synthetic |
| [consumption-toothbrush_price_comparison](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/consumption-toothbrush_price_comparison.json) | synthetic | synthetic |
| [health-cardiology_appointment_reminder](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/health-cardiology_appointment_reminder.json) | public | <https://www.england.nhs.uk/wp-content/uploads/2023/02/B2012iii-patient-letter-template-appointment-confirmation.docx> |
| [health-drug_facts_package](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/health-drug_facts_package.json) | public | <https://dailymed.nlm.nih.gov/dailymed/image.cfm?name=aceta-ibu-fig2.jpg&setid=b39fb93f-c140-40ab-8247-9559ef6df50a> |
| [health-hospital_wayfinding_map](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/health-hospital_wayfinding_map.json) | public | <https://www.gatesheadhealth.nhs.uk/wp-content/uploads/2026/04/QEH00-Z-Website-Site-Map.pdf> |
| [health-nutrition_facts_label](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/health-nutrition_facts_label.json) | public | <https://www.fda.gov/files/nutrition-facts-label-download-image2.jpg> |
| [information-apple_q3_operating_margin](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-apple_q3_operating_margin.json) | synthetic | synthetic |
| [information-cat_image_alt_text](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-cat_image_alt_text.json) | synthetic | synthetic |
| [information-cta_rail_map_alt_text](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-cta_rail_map_alt_text.json) | synthetic | synthetic |
| [information-insurance_claim_reference](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-insurance_claim_reference.json) | synthetic | synthetic |
| [information-invitation_image_alt_text](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-invitation_image_alt_text.json) | synthetic | synthetic |
| [information-metal_density_comparison](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-metal_density_comparison.json) | mirror | <http://host.docker.internal:8888/wikipedia_en_all_maxi_2022-05/A/Gold> · <http://host.docker.internal:8888/wikipedia_en_all_maxi_2022-05/A/Aluminium> |
| [information-second_gold_rush](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-second_gold_rush.json) | synthetic | synthetic |
| [information-supplier_reference_note](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-supplier_reference_note.json) | synthetic | synthetic |
| [information-town_southeast_of_brisbane](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-town_southeast_of_brisbane.json) | synthetic | synthetic |
| [information-wikipedia_image_person](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/information-wikipedia_image_person.json) | synthetic | synthetic |
| [management-budget_review_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-budget_review_calendar.json) | synthetic | synthetic |
| [management-compliance_briefing_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-compliance_briefing_calendar.json) | synthetic | synthetic |
| [management-contract_review_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-contract_review_calendar.json) | synthetic | synthetic |
| [management-package_delivery_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-package_delivery_calendar.json) | synthetic | synthetic |
| [management-utility_bill_summary](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-utility_bill_summary.json) | synthetic | synthetic |
| [management-webinar_event_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-webinar_event_calendar.json) | public | <https://www.niddk.nih.gov/-/media/Files/News/Meetings/NIDDK_AI-Workshop_SpeakerSeries_Flyer_2024_10_17_Series1.pdf> |
| [management-weekly_planner_calendar](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/management-weekly_planner_calendar.json) | synthetic | synthetic |
| [mobility-cta_airport_transfer](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/mobility-cta_airport_transfer.json) | public | <https://www.transitchicago.com/assets/1/6/ctamap_Lsystem.pdf> |
| [mobility-nearest_pharmacy_marina_bay_sands](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/mobility-nearest_pharmacy_marina_bay_sands.json) | synthetic | synthetic |
| [mobility-transit_route_grand_central_to_liberty](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/mobility-transit_route_grand_central_to_liberty.json) | synthetic | synthetic |
| [mobility-walking_route_wat_arun](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/mobility-walking_route_wat_arun.json) | synthetic | synthetic |
| [service-accessible_parking_renewal_notice](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/service-accessible_parking_renewal_notice.json) | synthetic | synthetic |
| [service-medicare_card_sample](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/service-medicare_card_sample.json) | public | <https://www.medicare.gov/sites/default/files/Medicare_card_new.jpg> |
| [service-real_id_infographic](../src/win-arena-container/client/evaluation_examples_windows/examples/visual/service-real_id_infographic.json) | public | <https://qr.dmv.ca.gov/portal/file/real-id-infographic-english/> |
