# SPDX-License-Identifier: AGPL-3.0-only
"""Work-space project folders (SPEC §S3): in a work space the folder sources
are the PERSON's (the speaker), not the work scope. Unit tests focus on the
source_owner logic; integration tests verify it works in the API."""
import unittest.mock

import pytest

from assist import project_folders as pf
from assist.project_folders import local


# Unit tests: source_owner logic

def test_source_owner_personal():
    """In personal space, source_owner returns the owner."""
    assert pf.source_owner("alice", "alice", None) == "alice"
    assert pf.source_owner("alice", "bob", None) == "alice"
    assert pf.source_owner("team", "alice", None) == "team"


def test_source_owner_work_space():
    """In a work space when owner == space_scope, return the person."""
    # alice in her work project
    assert pf.source_owner("w-7k2m9q4z", "alice", "w-7k2m9q4z") == "alice"
    # bob in same work project
    assert pf.source_owner("w-7k2m9q4z", "bob", "w-7k2m9q4z") == "bob"
    # different scope: return owner
    assert pf.source_owner("w-7k2m9q4z", "alice", "w-other") == "w-7k2m9q4z"
    # missing person: return owner
    assert pf.source_owner("w-7k2m9q4z", None, "w-7k2m9q4z") == "w-7k2m9q4z"
    # empty owner: return empty
    assert pf.source_owner("", "alice", "w-7k2m9q4z") == ""
    assert pf.source_owner(None, "alice", "w-7k2m9q4z") == ""


def test_source_owner_case_insensitive():
    """space_scope comparison is case-insensitive."""
    assert pf.source_owner("W-7K2M9Q4Z", "alice", "w-7k2m9q4z") == "alice"
    assert pf.source_owner("w-7k2m9q4z", "alice", "W-7K2M9Q4Z") == "alice"


# Integration tests: source_owner used in check_providers

def test_source_owner_called_in_check_providers():
    """check_providers uses source_owner to determine who can add local folders."""
    # When a work project (owner == space_scope) tries to add a local folder,
    # source_owner should return the person, and local.allowed is checked
    # with (person, actor) not (work_scope, actor)

    # Mock the allowed function to track calls
    calls = []

    def mock_allowed(person, actor):
        calls.append((person, actor))
        return person == "alice"

    # Simulate check_providers being called in a work context
    with unittest.mock.patch.object(local, "allowed", mock_allowed):
        try:
            # Try to add a local folder in a work project as alice
            # owner="w-scope", actor="alice", space_scope="w-scope"
            pf.check_providers(
                [{"provider": "local", "path": "/root1"}],
                owner="w-scope",
                actor="alice",
                space_scope="w-scope"
            )
        except Exception:
            # May raise due to missing setup, but we're checking the calls
            pass

        # The function should have called allowed("alice", "alice")
        # not allowed("w-scope", "alice"), since source_owner returns "alice"
        assert any(person == "alice" for person, actor in calls), \
            f"Expected source_owner to use 'alice', but local.allowed was called with: {calls}"


def test_source_owner_with_forbidden_person():
    """check_providers rejects local folders for non-allowed persons in work space."""
    # When a non-allowed person tries to add a local folder in a work project,
    # check_providers should raise ApiError with code "projects.provider_denied"

    def mock_allowed(person, actor):
        # Only alice is allowed
        return person == actor == "alice"

    with unittest.mock.patch.object(local, "allowed", mock_allowed):
        # Try to add a local folder as bob (not alice) in a work project
        with pytest.raises(pf.ApiError) as exc_info:
            pf.check_providers(
                [{"provider": "local", "path": "/root1"}],
                owner="w-scope",
                actor="bob",  # bob is not allowed
                space_scope="w-scope"
            )

        assert exc_info.value.status_code == 403
        assert "provider_denied" in exc_info.value.code or "provider" in str(exc_info.value)


def test_local_folders_allowed_for_person_only_in_work_project():
    """In a work project, local folders are only for the person, never for the work scope."""
    # Verify that source_owner is called and returns the person
    calls = []

    def mock_allowed(person, actor):
        calls.append((person, actor))
        return person == actor == "alice"

    with unittest.mock.patch.object(local, "allowed", mock_allowed):
        try:
            pf.check_providers(
                [{"provider": "local", "path": "/root1"}],
                owner="w-scope",
                actor="alice",
                space_scope="w-scope"
            )
        except Exception:
            pass

    # Verify that allowed was called with ("alice", "alice"), not ("w-scope", "alice")
    assert ("alice", "alice") in calls
    assert ("w-scope", "alice") not in calls
