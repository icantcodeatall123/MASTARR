import { Navigate, useNavigate, useParams } from "react-router";
import { HostPage } from "@/components/layout/shared";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { DriveSpacePage } from "./DriveSpacePage";
import { DuplicatesPage } from "./DuplicatesPage";
import { OrphansPage } from "./OrphansPage";
import { RecycleBinPage } from "./RecycleBinPage";

const TABS = [
  { value: "drive-space", label: "Drive Space", Page: DriveSpacePage },
  { value: "duplicates", label: "Duplicates", Page: DuplicatesPage },
  { value: "orphans", label: "Orphaned Files", Page: OrphansPage },
  { value: "recycle-bin", label: "Recycle Bin", Page: RecycleBinPage },
];

/** Library > File Management: Drive Space, Duplicates, Orphaned Files and the Recycle Bin on one page, a tab each
 * (/files/<tab>, so the old addresses open their tab). */
export function FileManagementPage() {
  const { tab } = useParams();
  const navigate = useNavigate();
  const current = TABS.find((t) => t.value === tab);
  if (!current) return <Navigate to="/files/drive-space" replace />;
  const tabs = (
    <Tabs value={current.value} onValueChange={(v) => navigate(`/files/${v}`)}>
      <TabsList>
        {TABS.map((t) => (
          <TabsTrigger key={t.value} value={t.value}>
            {t.label}
          </TabsTrigger>
        ))}
      </TabsList>
    </Tabs>
  );
  return (
    <HostPage.Provider value={{ title: "File Management", tabs }}>
      <current.Page />
    </HostPage.Provider>
  );
}
