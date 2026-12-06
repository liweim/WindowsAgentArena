from .chrome import (
    get_default_search_engine,
    get_cookie_data,
    get_bookmarks,
    get_open_tabs_info,
    get_pdf_from_url,
    get_shortcuts_on_desktop,
    get_history,
    get_page_info,
    get_enabled_experiments,
    get_chrome_language,
    get_chrome_font_size,
    get_profile_name,
    get_number_of_search_results,
    get_googledrive_file,
    get_active_tab_info,
    get_youtube_captions_enabled,
    get_active_tab_contains_text,
    get_google_maps_state,
    get_enable_do_not_track,
    get_live_caption_enabled,
    get_browser_video_captions_enabled,
    get_live_caption_languages,
    get_enable_enhanced_safety_browsing,
    get_new_startup_page,
    get_find_unpacked_extension_path,
    get_data_delete_automacally,
    get_active_tab_html_parse,
    get_active_tab_url_parse,
    get_gotoRecreationPage_and_get_html_content,
    get_url_dashPart,
    get_active_url_from_accessTree,
    get_find_installed_extension_name,
    get_info_from_website,
    get_active_tab_info_simple,
    get_chrome_page_zoom_from_access_tree,
    get_chrome_page_zoom_from_preferences,
    get_coupon_code_value,
)
from .file import get_cloud_file, get_vm_file, get_cache_file, get_content_from_vm_file, get_vm_file_exists_in_vm_folder, get_desktop_file_content
from .fileexplorer import (
    get_vm_folder_exists_in_documents, 
    get_vm_file_exists_in_desktop,
    get_are_files_sorted_by_modified_time,
    get_is_details_view,
    get_all_png_file_names,
    get_zipped_folder_in_desktop,
    get_is_all_docx_in_archive,
    get_is_file_hidden,
    get_vm_active_window_title,
    get_is_directory_read_only_for_user,
    get_are_all_images_tagged,
    get_is_file_desktop,
    get_vm_library_folders,
    get_is_files_moved_downloads,
    get_is_file_saved_desktop,
    get_desktop_file_text
)
from .general import (
    get_vm_command_line,
    get_vm_terminal_output,
    get_vm_command_error,
    get_sticky_notes_content,
    get_persistent_handoff_text,
    get_mysql_query,
    get_magento_product_match,
    get_magento_cms_page_match,
    get_windows_animation_effects_enabled,
    get_windows_text_cursor_indicator_enabled,
    get_windows_always_show_scrollbars,
    get_windows_hardware_text_suggestions_enabled,
    get_windows_transparency_effects_enabled,
    get_windows_dark_contrast_enabled,
)
from .gimp import get_gimp_config_file
from .impress import get_audio_in_slide, get_background_image_in_slide
from .info import get_vm_screen_size, get_vm_window_size, get_vm_wallpaper, get_list_directory
from .misc import get_rule, get_accessibility_tree, get_rule_relativeTime, get_time_diff_range
from .replay import get_replay
from .vlc import get_vlc_playing_info, get_vlc_config, get_default_video_player
from .vscode import get_vscode_config
from .calc import get_conference_city_in_order
from .microsoftpaint import (
    get_is_red_circle_present_on_canvas,
    get_image_dimension_matches_input
)
from .windows_clock import get_check_if_timer_started, get_check_if_world_clock_exists
from .thunderbird import get_thunderbird_calendar_events, get_thunderbird_drafts
from .edge import get_profile_name_from_edge, get_favorites, get_cookie_data_for_edge, get_history_for_edge, get_enable_do_not_track_from_edge, get_enable_enhanced_safety_browsing_from_edge, get_data_delete_automacally_from_edge, get_edge_font_size, get_default_search_engine_from_edge, get_url_shortcuts_on_desktop, get_edge_immersive_reader_state
from .settings import (
    get_night_light_state,
    get_default_browser,
    get_storage_sense_run_frequency,
    get_active_hours_of_user_to_not_interrupt_for_windows_updates,
    get_system_timezone,
    get_desktop_background,
    get_system_notifications,
    get_mono_audio_enabled,
    get_visual_audio_alerts,
    get_notification_duration,
    get_caption_style_names,
    get_selected_caption_style_name,
    get_windows_caption_text_large,
    get_access_tree_and_process,
    get_narrator_status
)
from .msedge import (
    get_edge_home_page,
    get_validate_pwa_installed,
    get_edge_default_download_folder
)
from .settings import get_windows_text_enlarged, get_magnifier_enlarged, get_windows_text_size
from .chrome import get_chrome_text_enlarged, get_accessible_media_captions, get_accessible_page_scale
from .chrome import get_chrome_reference_links_accessible
from .accessibility import (
    get_accessibility_alternatives,
    get_windows_accessibility_capability,
    get_accessible_screen_scale,
    get_accessible_caption_size,
    get_windows_live_captions_accessible,
)
