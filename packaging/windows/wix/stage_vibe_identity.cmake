if(CPACK_GENERATOR STREQUAL "WIX")
    execute_process(COMMAND powershell.exe -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned
        -File "${CMAKE_CURRENT_LIST_DIR}/write_vibe_payload_identity.ps1"
        -Stage "${CPACK_TEMPORARY_INSTALL_DIRECTORY}" -Destination "${CPACK_VIBE_GUARD_MANIFEST}"
        COMMAND_ERROR_IS_FATAL ANY)
endif()
