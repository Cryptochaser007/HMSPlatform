import type { AbhaProfile } from '../../types';

export type IdentityPreview = AbhaProfile & {
  verification_id?: string;
  abdm_mode?: string;
};

export function identityPreview(data: Record<string, unknown>): IdentityPreview {
  if (Array.isArray(data.accounts)) {
    throw new Error(data.accounts.length === 0
      ? 'No account returned. Review the identifier with the patient.'
      : 'Multiple accounts returned. Verify one account with the patient before linking.');
  }
  const text = (name:string) => typeof data[name] === 'string' ? String(data[name]).trim() : '';
  const number = text('healthIdNumber') || text('ABHANumber');
  const address = text('healthId') || text('preferredAbhaAddress');
  if (!text('name') || !/^[0-9]{14}$/.test(number.replace(/-/g, ''))) {
    throw new Error('The response did not include a patient name and ABHA number. Please verify again.');
  }
  const mode = text('abdm_mode');
  const verified = (mode === 'SANDBOX' || mode === 'PRODUCTION') && data.kycVerified === true
    && data.kycStatus === 'VERIFIED' && !!address && !!text('verification_id');
  return {
    name: text('name'), health_id: address, health_id_number: number, gender: text('gender'),
    year_of_birth: Number(data.yearOfBirth) || undefined, month_of_birth: Number(data.monthOfBirth) || undefined,
    day_of_birth: Number(data.dayOfBirth) || undefined, mobile: text('mobile'), address: text('address'),
    district: text('districtName'), state: text('stateName'), pincode: text('pincode'),
    abdm_mode: mode, kycVerified: verified, verification_id: verified ? text('verification_id') : undefined,
  };
}

export function evidenceLabel(profile: IdentityPreview) {
  if (profile.abdm_mode === 'MOCK') return 'Simulation only';
  return profile.kycVerified && profile.verification_id ? 'OTP identity confirmed' : 'Unverified preview';
}
