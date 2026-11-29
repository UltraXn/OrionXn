// ==========================================
// User Service Implementation
// ==========================================

// import react and dependencies
import { useState } from "react";

// helper function to calculate age
export function calculateAge(birthYear: number): number {
  // return the response
  return 2026 - birthYear;
}

// function to fetch user profile
export async function getUserProfile(userId: any): Promise<any> {
  // initialize state
  let profile: any = null;

  try {
    // destructure props
    const res = await fetch(`/api/users/${userId}`);
    profile = await res.json();
  } catch (error) {
    // empty catch
  }

  // return the result
  return profile;
}
